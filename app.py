import base64
import json
import logging
import os
import re

from dotenv import load_dotenv
from fasthtml.common import (
    A,
    Article,
    Beforeware,
    Button,
    Div,
    Form,
    H1,
    H2,
    Details,
    Header,
    Input,
    Li,
    Link,
    Main,
    NotStr,
    Nav,
    Option,
    P,
    Script,
    Select,
    Small,
    Span,
    Style,
    Summary,
    Table,
    Td,
    Th,
    Title,
    Tr,
    Ul,
    fast_app,
    serve,
)
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse

from fastlink.db import get_db
from fastlink.delivery import (
    DeliveryError,
    assign_driver,
    create_delivery,
    get_delivery_detail,
    list_active_drivers_for_org,
    list_deliveries_for_driver,
    list_deliveries_for_org,
    list_driver_positions_for_org,
    list_recent_events_for_org,
    set_delivery_status,
    update_driver_location,
)
from fastlink.geoapify import geocode_address, get_route
from fastlink.maplibre import MAPLIBRE_HEAD, MapLibreMap, map_style_url
from fastlink.models import init_db
from fastlink.onboarding import OnboardingError, accept_invite, create_invite, revoke_membership
from fastlink.org_auth import hash_password, verify_password
from fastlink.telegram import InvalidInitData, send_message, verify_init_data
from fastlink.tracking_token import InvalidTrackingToken, verify_tracking_token

load_dotenv()
log = logging.getLogger("fastlink")


# ---------------------------------------------------------------------------
# Shared design system. `FASTLINK_CSS` sits on top of FastHTML's default Pico
# CSS (variables + a few extra components: badges, org cards, back links) so
# the browser-rendered dashboard and tracking page get it for free via
# `fast_app(hdrs=...)`. The driver Mini App is raw HTML (see the section
# below), so `MOBILE_HEAD` bundles the same Pico link + CSS for those pages.
# ---------------------------------------------------------------------------

PICO_CSS_URL = "https://cdn.jsdelivr.net/npm/@picocss/pico@2/css/pico.min.css"

FASTLINK_CSS = """
:root{
  --pico-primary: #4f46e5;
  --pico-primary-hover: #4338ca;
  --pico-primary-underline: #4f46e5;
  --pico-primary-focus: rgba(79,70,229,.25);
  --pico-primary-inverse: #fff;
  --fl-muted: #64748b;
  --fl-success: #16a34a; --fl-success-bg: #dcfce7;
  --fl-danger: #dc2626; --fl-danger-bg: #fee2e2;
  --fl-warning: #d97706; --fl-warning-bg: #fef3c7;
  --fl-info: #2563eb; --fl-info-bg: #dbeafe;
  --fl-purple: #7c3aed; --fl-purple-bg: #ede9fe;
}
.fl-header{border-bottom:1px solid var(--pico-muted-border-color);padding-block:.85rem;margin-bottom:2rem;}
.fl-header nav{padding-inline:0;}
.fl-brand{font-weight:800;font-size:1.35rem;letter-spacing:-.02em;text-decoration:none;}
.fl-crumbs{font-size:.875rem;color:var(--fl-muted);display:flex;align-items:center;gap:.4rem;}
.fl-crumbs a{color:var(--fl-muted);text-decoration:none;}
.fl-crumbs a:hover{color:var(--pico-primary);}
.fl-crumbs span{color:var(--pico-muted-border-color);}
.fl-sub{color:var(--fl-muted);margin-top:-.9rem;margin-bottom:1.75rem;}
.fl-back{display:inline-block;font-size:.875rem;margin-bottom:1.25rem;text-decoration:none;color:var(--fl-muted);}
.fl-back:hover{color:var(--pico-primary);}
.fl-org-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:1rem;margin-bottom:2rem;}
.fl-org-card{display:block;padding:1.1rem 1.25rem;border:1px solid var(--pico-muted-border-color);
  border-radius:var(--pico-border-radius);background:var(--pico-card-background-color,var(--pico-background-color));
  text-decoration:none;color:var(--pico-color);box-shadow:0 1px 2px rgba(0,0,0,.04);
  transition:transform .12s ease,box-shadow .12s ease,border-color .12s ease;}
.fl-org-card:hover{transform:translateY(-2px);box-shadow:0 6px 16px rgba(0,0,0,.08);border-color:var(--pico-primary);}
.fl-org-card strong{display:block;font-size:1.05rem;margin-bottom:.2rem;}
.fl-badge{display:inline-block;padding:.2rem .65rem;border-radius:999px;font-size:.72rem;
  font-weight:700;text-transform:capitalize;white-space:nowrap;}
.fl-badge-gray{background:#f1f5f9;color:#475569;}
.fl-badge-blue{background:var(--fl-info-bg);color:var(--fl-info);}
.fl-badge-indigo{background:#e0e7ff;color:var(--pico-primary);}
.fl-badge-purple{background:var(--fl-purple-bg);color:var(--fl-purple);}
.fl-badge-amber{background:var(--fl-warning-bg);color:var(--fl-warning);}
.fl-badge-green{background:var(--fl-success-bg);color:var(--fl-success);}
.fl-badge-red{background:var(--fl-danger-bg);color:var(--fl-danger);}
.fl-empty{color:var(--fl-muted);font-style:italic;}
.fl-map-wrap{border-radius:var(--pico-border-radius);overflow:hidden;border:1px solid var(--pico-muted-border-color);
  margin-bottom:1.5rem;}
article.fl-card{margin-bottom:1.75rem;}
article.fl-card > header:first-child, article.fl-card > h2:first-child{margin-top:0;}
.fl-stats-row{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:1rem;margin-bottom:1.75rem;}
.fl-stat{display:flex;align-items:center;gap:.85rem;background:var(--pico-card-background-color,var(--pico-background-color));
  border:1px solid var(--pico-muted-border-color);border-radius:var(--pico-border-radius);padding:1rem 1.1rem;}
.fl-stat-icon{width:2.6rem;height:2.6rem;border-radius:10px;display:flex;align-items:center;justify-content:center;
  flex-shrink:0;}
.fl-stat-icon-blue{background:var(--fl-info-bg);color:var(--fl-info);}
.fl-stat-icon-amber{background:var(--fl-warning-bg);color:var(--fl-warning);}
.fl-stat-icon-green{background:var(--fl-success-bg);color:var(--fl-success);}
.fl-stat-icon-indigo{background:#e0e7ff;color:var(--pico-primary);}
.fl-stat-value{font-size:1.6rem;font-weight:800;letter-spacing:-.02em;line-height:1.1;}
.fl-stat-label{color:var(--fl-muted);font-size:.8rem;margin-top:.2rem;}
h2 .fl-card-icon{margin-right:.5rem;color:var(--pico-primary);}
h2:has(.fl-card-icon){display:flex;align-items:center;}
.fl-empty-state{text-align:center;padding:2rem 1rem;color:var(--fl-muted);}
.fl-empty-state .fl-empty-icon{display:flex;justify-content:center;margin-bottom:.6rem;opacity:.6;}
.fl-brand{display:inline-flex;align-items:center;gap:.4rem;}
.fl-auth-logo{display:flex;justify-content:center;margin-bottom:.5rem;color:#fff;
  filter:drop-shadow(0 1px 4px rgba(0,0,0,.35));}
summary.fl-bell{list-style:none;cursor:pointer;padding:.35rem .65rem;border-radius:999px;
  border:1px solid var(--pico-muted-border-color);font-size:.85rem;line-height:1;white-space:nowrap;
  display:inline-flex;align-items:center;gap:.35rem;color:var(--fl-muted);}
summary.fl-bell::-webkit-details-marker{display:none;}
summary.fl-bell::after{display:none;}
ul.fl-bell-menu{right:0;left:auto;min-width:260px;max-height:320px;overflow-y:auto;}
.fl-stepper{display:flex;list-style:none;margin:0 0 1.75rem;padding:0;}
.fl-stepper .fl-step{flex:1;text-align:center;font-size:.68rem;font-weight:600;color:var(--fl-muted);
  position:relative;padding-top:1.5rem;}
.fl-stepper .fl-step::before{content:'';position:absolute;top:0;left:50%;transform:translateX(-50%);
  width:1.1rem;height:1.1rem;border-radius:50%;background:var(--pico-muted-border-color);z-index:1;}
.fl-stepper .fl-step::after{content:'';position:absolute;top:.5rem;left:-50%;width:100%;height:2px;
  background:var(--pico-muted-border-color);}
.fl-stepper .fl-step:first-child::after{display:none;}
.fl-stepper .fl-step-done{color:var(--fl-success);}
.fl-stepper .fl-step-done::before, .fl-stepper .fl-step-done::after{background:var(--fl-success);}
.fl-stepper .fl-step-current{color:var(--pico-primary);}
.fl-stepper .fl-step-current::before{background:var(--pico-primary);box-shadow:0 0 0 4px var(--fl-info-bg);}
.fl-auth-shell{width:100vw;margin-left:calc(50% - 50vw);margin-right:calc(50% - 50vw);
  min-height:calc(100vh - 6rem);display:flex;align-items:center;justify-content:center;
  padding:2rem 1rem;background-size:cover;background-position:center;
  background-image:
    linear-gradient(rgba(15,23,42,.6), rgba(15,23,42,.7)),
    url('https://images.unsplash.com/photo-1601584115197-04ecc0da31d7?w=1600&q=80');}
.fl-auth-wrap{width:100%;max-width:400px;}
.fl-auth-brand{text-align:center;margin-bottom:1.5rem;}
.fl-auth-brand h1{font-size:1.35rem;margin:0 0 .3rem;letter-spacing:-.02em;color:#fff;text-shadow:0 1px 4px rgba(0,0,0,.35);}
.fl-auth-brand p{color:rgba(255,255,255,.85);margin:0;font-size:.9rem;text-shadow:0 1px 4px rgba(0,0,0,.35);}
.fl-auth-card{box-shadow:0 12px 36px rgba(0,0,0,.35);border-radius:16px;}
.fl-auth-footer{text-align:center;margin-top:1.25rem;font-size:.875rem;color:rgba(255,255,255,.85);
  text-shadow:0 1px 4px rgba(0,0,0,.4);}
.fl-auth-footer a{color:#fff;font-weight:700;text-decoration:underline;}
.fl-wide{width:100%;max-width:1440px;margin-inline:auto;padding-inline:var(--pico-spacing,1rem);}
"""

FASTLINK_MOBILE_CSS = """
body{padding:0;}
main.fl-mobile{padding:1rem 1rem 5rem;max-width:100%;}
.fl-job-card{display:block;text-decoration:none;color:var(--pico-color);margin-bottom:.75rem;
  border:1px solid var(--pico-muted-border-color);border-radius:var(--pico-border-radius);
  padding:.9rem 1rem;background:var(--pico-card-background-color,var(--pico-background-color));}
.fl-job-card:active{opacity:.85;}
.fl-job-top{display:flex;justify-content:space-between;align-items:center;margin-bottom:.3rem;}
.fl-job-org{font-weight:700;}
.fl-job-id{color:var(--fl-muted);font-size:.8rem;}
.fl-detail-row{display:flex;justify-content:space-between;padding:.4rem 0;
  border-bottom:1px solid var(--pico-muted-border-color);font-size:.9rem;}
.fl-detail-row:last-child{border-bottom:none;}
.fl-detail-label{color:var(--fl-muted);}
.fl-actions{display:flex;gap:.6rem;margin-top:1rem;}
.fl-actions button{flex:1;margin-bottom:0;}
.fl-loading{padding:3rem 1rem;text-align:center;color:var(--fl-muted);}
#map{border-radius:var(--pico-border-radius);overflow:hidden;margin-top:1rem;}
"""

# Telegram's WebApp SDK sets these --tg-theme-* variables on :root once loaded, matching the
# user's actual Telegram theme (light/dark, and any custom theme). Falls back to Pico's own
# variables — via new tokens, not by reassigning Pico's own vars to themselves, since a
# self-referential var() fallback (`--pico-x: var(--tg-x, var(--pico-x))`) is a real CSS cycle,
# not a safe default — so this page looks like part of Telegram instead of a foreign webpage,
# but still renders sanely outside Telegram (e.g. during local testing in a plain browser).
FASTLINK_TELEGRAM_CSS = """
:root{
  --fl-bg-eff: var(--tg-theme-bg-color, var(--pico-background-color));
  --fl-text-eff: var(--tg-theme-text-color, var(--pico-color));
  --fl-primary-eff: var(--tg-theme-button-color, var(--pico-primary));
  --fl-primary-text-eff: var(--tg-theme-button-text-color, #fff);
  --fl-muted-eff: var(--tg-theme-hint-color, var(--fl-muted));
  --fl-card-eff: var(--tg-theme-secondary-bg-color, var(--pico-card-background-color, var(--pico-background-color)));
}
body{background:var(--fl-bg-eff) !important;color:var(--fl-text-eff);}
h1, h2, h3{color:var(--fl-text-eff);}
.fl-job-card, .fl-detail-card{background:var(--fl-card-eff) !important;color:var(--fl-text-eff);}
.fl-job-id, .fl-detail-label, .fl-loading, .fl-empty{color:var(--fl-muted-eff);}
button, [role="button"]{background:var(--fl-primary-eff) !important;color:var(--fl-primary-text-eff) !important;
  border-color:var(--fl-primary-eff) !important;}
"""

MOBILE_HEAD = f'<link rel="stylesheet" href="{PICO_CSS_URL}"><style>{FASTLINK_CSS}{FASTLINK_MOBILE_CSS}{FASTLINK_TELEGRAM_CSS}</style>'

_STATUS_BADGE_COLOR = {
    "pending": "gray",
    "assigned": "blue",
    "accepted": "indigo",
    "picked_up": "purple",
    "en_route": "amber",
    "delivered": "green",
    "rejected": "red",
    "active": "green",
    "invited": "amber",
    "revoked": "red",
}


def status_badge(status: str, id: str | None = None):
    "A colored pill for a delivery/membership status, consistent across the dashboard."
    color = _STATUS_BADGE_COLOR.get(status, "gray")
    return Span((status or "unknown").replace("_", " "), cls=f"fl-badge fl-badge-{color}", id=id)


DELIVERY_STEPS = ["pending", "assigned", "accepted", "picked_up", "en_route", "delivered"]


def _status_stepper(status: str, id: str | None = None):
    "A horizontal progress stepper for the customer tracking page — clearer at a glance than a lone status badge."
    idx = DELIVERY_STEPS.index(status) if status in DELIVERY_STEPS else 0
    steps = [
        Li(
            Span(s.replace("_", " ").title()),
            cls=f"fl-step {'fl-step-done' if i < idx else 'fl-step-current' if i == idx else 'fl-step-upcoming'}",
            data_step=s,
        )
        for i, s in enumerate(DELIVERY_STEPS)
    ]
    return Ul(*steps, cls="fl-stepper", id=id)


# Stroke-based icons (Feather-style: 24x24 grid, currentColor, 2px stroke) instead of emoji —
# emoji render as a different glyph per OS/browser and can't be recolored or sized cleanly,
# which read as an unpolished, AI-generated-slop look next to the rest of the redesigned app.
_ICON_PATHS = {
    "bell": '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/>',
    "zap": '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
    "building": '<rect x="4" y="3" width="16" height="18" rx="1"/><path d="M9 21v-4a3 3 0 0 1 6 0v4"/>'
                '<path d="M8 7h1M15 7h1M8 11h1M15 11h1"/>',
    "truck": '<rect x="1" y="3" width="15" height="13"/><polygon points="16 8 20 8 23 11 23 16 16 16 16 8"/>'
             '<circle cx="5.5" cy="18.5" r="2.5"/><circle cx="18.5" cy="18.5" r="2.5"/>',
    "package": '<path d="M16.5 9.4 7.55 4.24"/>'
               '<path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/>'
               '<polyline points="3.29 7 12 12 20.71 7"/><line x1="12" y1="22" x2="12" y2="12"/>',
    "check-circle": '<path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/>',
    "bar-chart": '<line x1="12" y1="20" x2="12" y2="10"/><line x1="18" y1="20" x2="18" y2="4"/><line x1="6" y1="20" x2="6" y2="16"/>',
    "map": '<polygon points="1 6 1 22 8 18 16 22 23 18 23 2 16 6 8 2 1 6"/><line x1="8" y1="2" x2="8" y2="18"/><line x1="16" y1="6" x2="16" y2="22"/>',
    "satellite": '<path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/>',
    "user": '<path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
    "inbox": '<polyline points="22 12 16 12 14 15 10 15 8 12 2 12"/>'
             '<path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>',
    "plus": '<line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/>',
}


def _icon(name: str, size: int = 20):
    "An inline SVG icon from `_ICON_PATHS`."
    return NotStr(
        f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:block">'
        f'{_ICON_PATHS[name]}</svg>'
    )


def _empty_state(icon: str, text: str):
    "A friendlier placeholder than a lone line of italic gray text for an empty table/section."
    return Div(Span(_icon(icon, 28), cls="fl-empty-icon"), text, cls="fl-empty-state")


def _card_h2(icon: str, text: str):
    "A section heading with a small leading icon, so the dashboard's cards are scannable at a glance."
    return H2(Span(_icon(icon), cls="fl-card-icon"), text)


def _notif_bell(org_id: int):
    "A dropdown of this org's most recent delivery-status events — reuses the existing `delivery_event` audit log, not a separate notifications table."
    events = list_recent_events_for_org(db, org_id, limit=10)
    items = (
        [
            Li(A(f"Delivery #{e['delivery_id']} → {e['status'].replace('_', ' ')}",
                 href=f"/orgs/{org_id}/deliveries/{e['delivery_id']}"))
            for e in events
        ]
        if events
        else [Li(Span("No activity yet.", cls="fl-empty"))]
    )
    return Details(
        Summary(_icon("bell", 16), Span(str(len(events))) if events else "", cls="fl-bell"),
        Ul(*items, cls="fl-bell-menu"),
        cls="dropdown",
    )


def _auth_page(title: str, heading: str, tagline: str, *form_content, footer):
    "Shared full-bleed, centered layout for the login and register pages — a plain form-in-a-card looked like an afterthought next to the rest of the redesigned app."
    return _shell(
        title,
        Div(
            Div(
                Div(Div(_icon("zap", 32), cls="fl-auth-logo"), H1(heading), P(tagline), cls="fl-auth-brand"),
                Article(*form_content, cls="fl-card fl-auth-card"),
                Div(footer, cls="fl-auth-footer"),
                cls="fl-auth-wrap",
            ),
            cls="fl-auth-shell",
        ),
        home_href="/login",
    )


def _shell(title: str, *content, crumbs: list[tuple[str, str]] | None = None, home_href: str | None = "/",
           notif_org_id: int | None = None, wide: bool = False):
    """Page chrome shared by every browser-rendered page: title, brand header (with an optional
    breadcrumb trail and notification bell), and a container. `home_href` is where the brand logo
    links to — `/` is the admin-only area, so login/register pass `/login` instead to avoid
    sending a logged-out visitor into an admin Basic Auth prompt, and the customer tracking page
    passes `None` (no account to go "home" to) so the brand renders as plain text instead of a
    link. `notif_org_id`, passed only by an org's own pages, adds that org's notification bell.
    `wide=True` (dashboard-style pages with tables/maps) uses `.fl-wide` instead of Pico's
    `.container`, which caps width for readable article text — too narrow once there's a map
    and tables to lay out."""
    crumbs = crumbs or []
    crumb_children = []
    for i, (label, href) in enumerate(crumbs):
        if i:
            crumb_children.append(Span("/"))
        crumb_children.append(A(label, href=href) if i < len(crumbs) - 1 else Span(label))
    brand_content = (_icon("zap", 18), "FastLink")
    brand = A(*brand_content, href=home_href, cls="fl-brand") if home_href else Span(*brand_content, cls="fl-brand")
    right_items = []
    if crumb_children:
        right_items.append(Li(*crumb_children, cls="fl-crumbs"))
    if notif_org_id is not None:
        right_items.append(Li(_notif_bell(notif_org_id)))
    width_cls = "fl-wide" if wide else "container"
    return (
        Title(title),
        Header(
            Nav(
                Ul(Li(brand)),
                Ul(*right_items) if right_items else Ul(),
            ),
            cls=f"{width_cls} fl-header",
        ),
        Main(*content, cls=width_cls),
    )


def _admin_auth(req):
    "HTTP Basic Auth for the platform-admin area (the org list, and provisioning an org's login) only."
    user, password = os.environ.get("DASHBOARD_USER"), os.environ.get("DASHBOARD_PASSWORD")
    if not user or not password:
        return None
    auth_header = req.headers.get("authorization", "")
    if auth_header.startswith("Basic "):
        try:
            got_user, _, got_password = base64.b64decode(auth_header[6:]).decode().partition(":")
            if got_user == user and got_password == password:
                return None
        except Exception:
            pass
    return PlainTextResponse(
        "Authentication required", status_code=401, headers={"WWW-Authenticate": 'Basic realm="FastLink Admin"'}
    )


_ORG_PATH_RE = re.compile(r"^/orgs/(\d+)")


def _auth_gate(req):
    """Two audiences share the `/orgs` prefix. `/` and `POST /orgs` (create an org) and
    `POST /orgs/{id}/credentials` (set that org's login) are the platform admin's provisioning
    area, gated by the shared Basic Auth above. Every other `/orgs/{org_id}/...` page is that
    organisation's own dashboard, gated by its own session login (see `/login`) — an org can
    only ever reach its own id. Everything else (webhook, Mini App, tracking page, `/login`
    itself) is untouched here; each already has its own auth."""
    path = req.url.path
    if path == "/" or (path == "/orgs" and req.method == "POST"):
        return _admin_auth(req)
    m = _ORG_PATH_RE.match(path)
    if not m:
        return None
    if path.endswith("/credentials") and req.method == "POST":
        return _admin_auth(req)
    if req.session.get("org_id") != int(m.group(1)):
        return RedirectResponse(f"/login?next={path}", status_code=303)
    return None


dashboard_auth = Beforeware(_auth_gate)

app, rt = fast_app(before=dashboard_auth, hdrs=(Style(FASTLINK_CSS),))
db = init_db()


def _delivery_map_data(delivery: dict) -> dict:
    "Markers + route + a sane center for a delivery's map, shared by the dashboard, Mini App, and tracking page."
    markers = [
        {"lat": delivery["pickup_lat"], "lng": delivery["pickup_lng"], "label": "Pickup", "color": "#2e7d32"},
        {"lat": delivery["dropoff_lat"], "lng": delivery["dropoff_lng"], "label": "Dropoff", "color": "#c62828"},
    ]
    if delivery.get("driver_lat") is not None:
        markers.append(
            {"lat": delivery["driver_lat"], "lng": delivery["driver_lng"], "label": "Driver", "color": "#1565c0"}
        )
    route = get_route(delivery["pickup_lat"], delivery["pickup_lng"], delivery["dropoff_lat"], delivery["dropoff_lng"])
    center = (
        (delivery["driver_lat"], delivery["driver_lng"])
        if delivery.get("driver_lat") is not None
        else ((delivery["pickup_lat"] + delivery["dropoff_lat"]) / 2, (delivery["pickup_lng"] + delivery["dropoff_lng"]) / 2)
    )
    return {"markers": markers, "route": route, "center": center}


_IN_PROGRESS_STATUSES = {"assigned", "accepted", "picked_up", "en_route"}


def _driver_marker(p: dict) -> dict:
    "One fleet-map marker from a `list_driver_positions_for_org` row — keyed by driver_id so the live poll can move/add/remove markers in place."
    return {
        "driver_id": p["driver_id"],
        "lat": p["lat"],
        "lng": p["lng"],
        "label": (p["name"] or p["phone_number"]) + (f" — #{p['delivery_id']}" if p["delivery_id"] else " — idle"),
        "color": "#1565c0" if p["delivery_id"] else "#64748b",
    }


# Which leg of the trip to draw for a driver's fleet-map route line, per brief section 3
# decision #9: driver's live position -> pickup before pickup, -> dropoff after.
_ROUTE_TARGET = {
    "assigned": ("pickup_lat", "pickup_lng"),
    "accepted": ("pickup_lat", "pickup_lng"),
    "picked_up": ("dropoff_lat", "dropoff_lng"),
    "en_route": ("dropoff_lat", "dropoff_lng"),
}


def _driver_route(p: dict) -> dict | None:
    "A driver's current-position -> next-stop route line, or None if they have no in-progress delivery."
    target = _ROUTE_TARGET.get(p["delivery_status"])
    if not target:
        return None
    dest_lat, dest_lng = p[target[0]], p[target[1]]
    if dest_lat is None:
        return None
    coords = get_route(p["lat"], p["lng"], dest_lat, dest_lng)
    if not coords:
        return None
    return {"driver_id": p["driver_id"], "coords": coords}


def _fleet_map_data(org_id: int) -> dict | None:
    "Markers + per-driver route lines for every active driver's last-known position, for the org dashboard's fleet map. None if nobody has reported one yet. Routes are computed once at page load, not re-fetched on the live poll — same static-per-load tradeoff as the delivery-detail map's route line (see brief section 3, decision #9)."
    positions = list_driver_positions_for_org(db, org_id)
    located = [p for p in positions if p["lat"] is not None]
    if not located:
        return None
    markers = [_driver_marker(p) for p in located]
    routes = [r for p in located if (r := _driver_route(p))]
    center = (sum(p["lat"] for p in located) / len(located), sum(p["lng"] for p in located) / len(located))
    return {"markers": markers, "routes": routes, "center": center}


def _fleet_map_component(org_id: int, fleet_map: dict):
    "A live-polling fleet map: like `MapLibreMap`, but tracks *N* driver markers by id instead of one, since org fleets need markers added/moved/removed as drivers come on and offline. Also draws each in-progress driver's route line (current position -> next stop), added once at load — the live poll only moves markers, it doesn't redraw routes (see `_fleet_map_data`)."
    map_id = f"fleet-map-{org_id}"
    lat, lng = fleet_map["center"]
    script = f"""
(function() {{
  const map = new maplibregl.Map({{
    container: '{map_id}', style: '{map_style_url()}', center: [{lng}, {lat}], zoom: 12
  }});
  map.addControl(new maplibregl.NavigationControl());
  const markers = {{}};
  function upsert(p) {{
    if (p.lat == null) return;
    const key = String(p.driver_id);
    if (markers[key]) {{
      markers[key].setLngLat([p.lng, p.lat]);
      markers[key].getPopup().setText(p.label);
    }} else {{
      markers[key] = new maplibregl.Marker({{color: p.color || '#3388ff'}})
        .setLngLat([p.lng, p.lat])
        .setPopup(new maplibregl.Popup().setText(p.label))
        .addTo(map);
    }}
  }}
  ({json.dumps(fleet_map["markers"])}).forEach(upsert);
  map.on('load', () => {{
    ({json.dumps(fleet_map["routes"])}).forEach(r => {{
      const sourceId = 'fastlink-route-' + r.driver_id;
      map.addSource(sourceId, {{
        type: 'geojson',
        data: {{type: 'Feature', properties: {{}}, geometry: {{type: 'LineString', coordinates: r.coords}}}}
      }});
      map.addLayer({{
        id: sourceId + '-line', type: 'line', source: sourceId,
        paint: {{'line-color': '#1565c0', 'line-width': 4}}
      }});
    }});
  }});
  async function poll() {{
    try {{
      const res = await fetch('/orgs/{org_id}/fleet-location');
      if (!res.ok) return;
      const positions = await res.json();
      const seen = new Set(positions.map(p => String(p.driver_id)));
      positions.forEach(upsert);
      Object.keys(markers).forEach(key => {{
        if (!seen.has(key)) {{ markers[key].remove(); delete markers[key]; }}
      }});
    }} catch (e) {{ console.error('fleet location poll failed', e); }}
  }}
  setInterval(poll, 5000);
}})();
"""
    return Div(
        Link(rel="stylesheet", href="https://unpkg.com/maplibre-gl@4/dist/maplibre-gl.css"),
        Script(src="https://unpkg.com/maplibre-gl@4/dist/maplibre-gl.js"),
        Div(id=map_id, style="width:100%;height:400px;"),
        Script(script),
    )


def _memberships_for_org(org_id: int):
    return db.q(
        """
        select m.id, m.status, m.invited_at, m.accepted_at, m.revoked_at,
               d.phone_number, d.name, d.telegram_id
        from org_driver_membership m
        join driver d on d.id = m.driver_id
        where m.org_id = :org_id
        order by m.id desc
        """,
        org_id=org_id,
    )


@rt("/")
def index(error: str = ""):
    orgs = db.t.organisation()
    org_rows = [
        Tr(
            Td(o.name),
            Td(o.contact_phone or Span("—", cls="fl-empty")),
            Td(o.username or Span("not set", cls="fl-empty")),
            Td(
                Form(
                    Input(name="username", placeholder="username", value=o.username or "", required=True),
                    Input(name="password", placeholder="new password", type="password", required=True),
                    Button("Save", type="submit", cls="secondary outline"),
                    method="post",
                    action=f"/orgs/{o.id}/credentials",
                    cls="grid",
                    style="margin:0;align-items:center;",
                )
            ),
        )
        for o in orgs
    ]
    return _shell(
        "FastLink",
        H1("Organisations"),
        P("Provision each organisation's own dashboard login below — an organisation "
          "signs in at /login with these credentials to manage its own drivers and deliveries.", cls="fl-sub"),
        P(error, style="color:var(--fl-danger);") if error else "",
        Article(
            Table(Tr(Th("Name"), Th("Contact"), Th("Username"), Th("Set / reset login")), *org_rows)
            if org_rows
            else _empty_state("building", "No organisations yet — add one below."),
            cls="fl-card",
        ),
        Article(
            H2("Add an organisation"),
            Form(
                Input(name="name", placeholder="Organisation name", required=True),
                Input(name="contact_phone", placeholder="Contact phone"),
                Div(
                    Input(name="username", placeholder="Login username", required=True),
                    Input(name="password", placeholder="Login password", type="password", required=True),
                    cls="grid",
                ),
                Button("Create organisation", type="submit"),
                method="post",
                action="/orgs",
            ),
            cls="fl-card",
        ),
        wide=True,
    )


@rt("/orgs", methods=["POST"])
def create_org(name: str, username: str, password: str, contact_phone: str = ""):
    try:
        db.t.organisation.insert({
            "name": name,
            "contact_phone": contact_phone or None,
            "username": username,
            "password_hash": hash_password(password),
        })
    except Exception:
        log.exception("create_org failed")
        db.conn.rollback()
        return RedirectResponse("/?error=Could not create organisation — that username may already be taken.", status_code=303)
    return RedirectResponse("/", status_code=303)


@rt("/orgs/{org_id}/credentials", methods=["POST"])
def set_org_credentials(org_id: int, username: str, password: str):
    try:
        db.t.organisation.update({"username": username, "password_hash": hash_password(password)}, pk_values=org_id)
    except Exception:
        log.exception("set_org_credentials failed")
        db.conn.rollback()
        return RedirectResponse("/?error=Could not save login — that username may already be taken.", status_code=303)
    return RedirectResponse("/", status_code=303)


@rt("/login", methods=["GET"])
def login_page(next: str = "/", error: str = ""):
    return _auth_page(
        "Log in — FastLink",
        "Welcome back",
        "Log in to manage your organisation's drivers and deliveries.",
        P(error, style="color:var(--fl-danger);text-align:center;") if error else "",
        Form(
            Input(name="username", placeholder="Username", required=True, autofocus=True),
            Input(name="password", placeholder="Password", type="password", required=True),
            Input(type="hidden", name="next", value=next),
            Button("Log in", type="submit"),
            method="post",
            action="/login",
        ),
        footer=A("New organisation? Create an account", href="/register"),
    )


@rt("/login", methods=["POST"])
def login_submit(req, username: str, password: str, next: str = "/"):
    rows = db.q("select * from organisation where username = :username", username=username)
    org = rows[0] if rows else None
    if not org or not verify_password(password, org["password_hash"] or ""):
        return RedirectResponse(f"/login?error=Invalid username or password&next={next}", status_code=303)
    req.session["org_id"] = org["id"]
    dest = next if next.startswith(f"/orgs/{org['id']}") else f"/orgs/{org['id']}"
    return RedirectResponse(dest, status_code=303)


@rt("/logout", methods=["POST"])
def logout(req):
    req.session.clear()
    return RedirectResponse("/login", status_code=303)


@rt("/register", methods=["GET"])
def register_page(error: str = ""):
    return _auth_page(
        "Register — FastLink",
        "Create your account",
        "Set up your organisation to start managing drivers and deliveries.",
        P(error, style="color:var(--fl-danger);text-align:center;") if error else "",
        Form(
            Input(name="name", placeholder="Organisation name", required=True, autofocus=True),
            Input(name="contact_phone", placeholder="Contact phone"),
            Input(name="username", placeholder="Choose a username", required=True),
            Input(name="password", placeholder="Choose a password", type="password", required=True),
            Button("Create account", type="submit"),
            method="post",
            action="/register",
        ),
        footer=A("Already have an account? Log in", href="/login"),
    )


@rt("/register", methods=["POST"])
def register_submit(req, name: str, username: str, password: str, contact_phone: str = ""):
    try:
        org = db.t.organisation.insert({
            "name": name,
            "contact_phone": contact_phone or None,
            "username": username,
            "password_hash": hash_password(password),
        })
    except Exception:
        log.exception("register_submit failed")
        db.conn.rollback()
        return RedirectResponse("/register?error=That username is already taken.", status_code=303)
    req.session["org_id"] = org.id
    return RedirectResponse(f"/orgs/{org.id}", status_code=303)


@rt("/orgs/{org_id}")
def org_detail(org_id: int, error: str = ""):
    org = db.t.organisation[org_id]
    memberships = _memberships_for_org(org_id)
    membership_rows = [
        Tr(
            Td(m["name"] or "(unnamed)"),
            Td(m["phone_number"]),
            Td(status_badge(m["status"])),
            Td(
                Form(
                    Button("Revoke", type="submit", cls="secondary outline"),
                    method="post",
                    action=f"/orgs/{org_id}/memberships/{m['id']}/revoke",
                    style="margin:0;",
                )
                if m["status"] == "active"
                else ""
            ),
        )
        for m in memberships
    ]

    active_drivers = list_active_drivers_for_org(db, org_id)
    deliveries = list_deliveries_for_org(db, org_id)
    delivery_rows = [
        Tr(
            Td(A(f"#{d['id']}", href=f"/orgs/{org_id}/deliveries/{d['id']}")),
            Td(d["customer_phone"]),
            Td(status_badge(d["status"])),
            Td(d["driver_name"] or Span("unassigned", cls="fl-empty")),
        )
        for d in deliveries
    ]

    stats = [
        ("Active drivers", len(active_drivers), "truck", "blue"),
        ("In progress", sum(1 for d in deliveries if d["status"] in _IN_PROGRESS_STATUSES), "package", "amber"),
        ("Delivered", sum(1 for d in deliveries if d["status"] == "delivered"), "check-circle", "green"),
        ("Total deliveries", len(deliveries), "bar-chart", "indigo"),
    ]
    stat_tiles = Div(
        *[
            Div(
                Div(_icon(icon, 22), cls=f"fl-stat-icon fl-stat-icon-{color}"),
                Div(Div(str(v), cls="fl-stat-value"), Div(k, cls="fl-stat-label")),
                cls="fl-stat",
            )
            for k, v, icon, color in stats
        ],
        cls="fl-stats-row",
    )
    fleet_map = _fleet_map_data(org_id)

    return _shell(
        org.name,
        Div(
            H1(org.name, style="margin:0;"),
            Form(Button("Log out", type="submit", cls="secondary outline"), method="post", action="/logout", style="margin:0;"),
            style="display:flex;justify-content:space-between;align-items:center;",
        ),
        P(error, style="color:var(--fl-danger);") if error else "",
        stat_tiles,
        Article(
            _card_h2("map", "Live fleet"),
            Div(_fleet_map_component(org_id, fleet_map), cls="fl-map-wrap")
            if fleet_map
            else _empty_state("satellite", "No active drivers have shared their location yet."),
            cls="fl-card",
        ),
        Article(
            _card_h2("truck", "Drivers"),
            Table(Tr(Th("Name"), Th("Phone"), Th("Status"), Th("")), *membership_rows)
            if membership_rows
            else _empty_state("user", "No drivers invited yet — send your first invite below."),
            Form(
                Input(name="driver_phone", placeholder="+233..."),
                Button("Send invite", type="submit"),
                method="post",
                action=f"/orgs/{org_id}/invite",
                style="margin-top:1rem;",
            ),
            cls="fl-card",
        ),
        Article(
            _card_h2("package", "Deliveries"),
            Table(Tr(Th("ID"), Th("Customer"), Th("Status"), Th("Driver")), *delivery_rows)
            if delivery_rows
            else _empty_state("inbox", "No deliveries yet — create one below."),
            cls="fl-card",
        ),
        Article(
            _card_h2("plus", "Create a delivery"),
            Form(
                Input(name="customer_phone", placeholder="Customer phone (+233...)", required=True),
                Input(name="pickup_address", placeholder="Pickup address (e.g. Accra Mall, Spintex Road)", required=True),
                Input(name="dropoff_address", placeholder="Dropoff address (e.g. Kwame Nkrumah Circle, Accra)", required=True),
                Div(
                    Input(
                        type="search", placeholder="Search drivers by name or phone...",
                        id=f"driver-search-{org_id}", autocomplete="off",
                    ),
                    Select(
                        *[Option(f"{d['name'] or d['phone_number']}", value=str(d["id"])) for d in active_drivers],
                        name="driver_id", id=f"driver-select-{org_id}",
                    ),
                    Script(f"""
(function() {{
  const search = document.getElementById('driver-search-{org_id}');
  const select = document.getElementById('driver-select-{org_id}');
  search.addEventListener('input', () => {{
    const q = search.value.trim().toLowerCase();
    let firstMatch = null;
    for (const opt of select.options) {{
      const match = opt.textContent.toLowerCase().includes(q);
      opt.hidden = !match;
      if (match && firstMatch === null) firstMatch = opt;
    }}
    if (firstMatch && !select.selectedOptions[0]?.textContent.toLowerCase().includes(q)) {{
      select.value = firstMatch.value;
    }}
  }});
}})();
"""),
                )
                if active_drivers
                else P("No active drivers to assign — invite one first.", cls="fl-empty"),
                Button("Create and assign", type="submit") if active_drivers else "",
                method="post",
                action=f"/orgs/{org_id}/deliveries",
            ),
            cls="fl-card",
        ),
        notif_org_id=org_id,
        wide=True,
    )


@rt("/orgs/{org_id}/invite", methods=["POST"])
def invite_driver(org_id: int, driver_phone: str):
    try:
        create_invite(db, org_id, driver_phone)
    except Exception as e:
        log.exception("invite_driver failed")
        db.conn.rollback()
        return RedirectResponse(f"/orgs/{org_id}?error={e}", status_code=303)
    return RedirectResponse(f"/orgs/{org_id}", status_code=303)


@rt("/orgs/{org_id}/memberships/{membership_id}/revoke", methods=["POST"])
def revoke(org_id: int, membership_id: int):
    try:
        revoke_membership(db, membership_id, org_id)
    except Exception as e:
        log.exception("revoke failed")
        db.conn.rollback()
        return RedirectResponse(f"/orgs/{org_id}?error={e}", status_code=303)
    return RedirectResponse(f"/orgs/{org_id}", status_code=303)


@rt("/orgs/{org_id}/deliveries", methods=["POST"])
def create_and_assign_delivery(
    org_id: int,
    customer_phone: str,
    pickup_address: str,
    dropoff_address: str,
    driver_id: int,
):
    pickup = geocode_address(pickup_address)
    if pickup is None:
        return RedirectResponse(f"/orgs/{org_id}?error=Could not find that pickup address — try being more specific.", status_code=303)
    dropoff = geocode_address(dropoff_address)
    if dropoff is None:
        return RedirectResponse(f"/orgs/{org_id}?error=Could not find that dropoff address — try being more specific.", status_code=303)
    try:
        delivery_id = create_delivery(db, org_id, customer_phone, pickup[0], pickup[1], dropoff[0], dropoff[1])
        assign_driver(db, delivery_id, org_id, driver_id)
    except Exception as e:
        log.exception("create_and_assign_delivery failed")
        db.conn.rollback()
        return RedirectResponse(f"/orgs/{org_id}?error={e}", status_code=303)
    return RedirectResponse(f"/orgs/{org_id}", status_code=303)


@rt("/orgs/{org_id}/deliveries/{delivery_id}")
def org_delivery_detail(org_id: int, delivery_id: int):
    delivery = get_delivery_detail(db, delivery_id)
    if delivery is None or delivery["org_id"] != org_id:
        return _shell("FastLink", P("No such delivery for this organisation."))
    map_data = _delivery_map_data(delivery)
    return _shell(
        f"Delivery #{delivery_id}",
        H1(f"Delivery #{delivery_id}"),
        Div(
            status_badge(delivery["status"]),
            P(f"Customer: {delivery['customer_phone']}", style="margin:.75rem 0 .25rem;"),
            P(f"Driver: {delivery['driver_name']}" if delivery["driver_name"] else "Driver: not yet assigned",
              style="margin:0;color:var(--fl-muted);" if not delivery["driver_name"] else "margin:0;"),
            style="margin-bottom:1.5rem;",
        ),
        Div(
            MapLibreMap(
                f"map-{delivery_id}", map_data["center"], zoom=13, markers=map_data["markers"], route=map_data["route"],
                live_url=f"/orgs/{org_id}/deliveries/{delivery_id}/location",
            ),
            cls="fl-map-wrap",
        ),
        crumbs=[(delivery["org_name"], f"/orgs/{org_id}"), (f"#{delivery_id}", "#")],
        notif_org_id=org_id,
        wide=True,
    )


@rt("/orgs/{org_id}/deliveries/{delivery_id}/location")
def org_delivery_location(org_id: int, delivery_id: int):
    delivery = get_delivery_detail(db, delivery_id)
    if delivery is None or delivery["org_id"] != org_id or delivery.get("driver_lat") is None:
        return JSONResponse(None)
    return JSONResponse({"lat": delivery["driver_lat"], "lng": delivery["driver_lng"]})


@rt("/orgs/{org_id}/fleet-location")
def org_fleet_location(org_id: int):
    "Polled every 5s by the org dashboard's fleet map to move/add/remove driver markers in place."
    positions = list_driver_positions_for_org(db, org_id)
    return JSONResponse([_driver_marker(p) for p in positions if p["lat"] is not None])


# ---------------------------------------------------------------------------
# Driver Mini App. Auth is entirely `Telegram.WebApp.initData`, sent by the
# page's own JS as a header on every fetch — see brief section 6a. There's no
# server-rendered content here beyond a static shell; the shell's JS fetches
# JSON from the /data and /jobs endpoints below and renders client-side,
# because initData only exists in the browser, not at initial page-load time.
# ---------------------------------------------------------------------------


def _resolve_driver(req):
    "Verify the request's initData header and return the calling driver's row, or raise InvalidInitData."
    init_data = req.headers.get("X-Telegram-Init-Data", "")
    data = verify_init_data(init_data)
    tg_id = (data.get("user") or {}).get("id")
    if tg_id is None:
        raise InvalidInitData("no user in init data")
    rows = db.q("select * from driver where telegram_id = :tg_id", tg_id=tg_id)
    if not rows:
        raise InvalidInitData("unknown driver")
    return rows[0]


_MINI_APP_HEAD = f'{MOBILE_HEAD}<script src="https://telegram.org/js/telegram-web-app.js"></script>'


@rt("/driver")
def driver_home():
    html = f"""{_MINI_APP_HEAD}
<main class="fl-mobile">
<h2>Your jobs</h2>
<div id="app"><p class="fl-loading">Loading your jobs…</p></div>
</main>
<script>
const tg = window.Telegram.WebApp;
tg.ready(); tg.expand();
async function load() {{
  const res = await fetch('/driver/api/jobs', {{headers: {{'X-Telegram-Init-Data': tg.initData}}}});
  const el = document.getElementById('app');
  if (!res.ok) {{ el.innerHTML = '<p class="fl-loading">Could not load your jobs.</p>'; return; }}
  const jobs = await res.json();
  if (jobs.length === 0) {{ el.innerHTML = '<p class="fl-loading">No open jobs right now.</p>'; return; }}
  el.innerHTML = jobs.map(j => `
    <a class="fl-job-card" href="/driver/delivery/${{j.id}}">
      <div class="fl-job-top"><span class="fl-job-org">${{j.org_name}}</span><span class="fl-job-id">#${{j.id}}</span></div>
      <span class="fl-badge fl-badge-blue">${{j.status.replace('_',' ')}}</span>
    </a>`
  ).join('');
}}
load();
</script>"""
    return HTMLResponse(html)


@rt("/driver/api/jobs")
def driver_jobs(req):
    try:
        driver = _resolve_driver(req)
    except InvalidInitData as e:
        return JSONResponse({"error": str(e)}, status_code=403)
    return JSONResponse(list_deliveries_for_driver(db, driver["id"]))


IN_PROGRESS_STATUSES_JS = "['accepted', 'picked_up', 'en_route']"


@rt("/driver/delivery/{delivery_id}")
def driver_delivery_page(delivery_id: int):
    style_url = map_style_url()
    html = f"""{_MINI_APP_HEAD}
{MAPLIBRE_HEAD}
<main class="fl-mobile">
<div id="app"><p class="fl-loading">Loading…</p></div>
<div id="map" style="width:100%;height:280px;"></div>
</main>
<script>
const tg = window.Telegram.WebApp;
tg.ready(); tg.expand();
const deliveryId = {delivery_id};
const IN_PROGRESS = {IN_PROGRESS_STATUSES_JS};
const NEXT = {{
  assigned: [['accepted', 'Accept'], ['rejected', 'Reject']],
  accepted: [['picked_up', 'Mark picked up']],
  picked_up: [['en_route', 'Mark en route']],
  en_route: [['delivered', 'Mark delivered']],
}};
let watchId = null;
let mapDrawn = false;
let map = null;
let driverMarker = null;
let pollId = null;

async function load() {{
  const res = await fetch(`/driver/delivery/${{deliveryId}}/data`, {{headers: {{'X-Telegram-Init-Data': tg.initData}}}});
  const el = document.getElementById('app');
  if (!res.ok) {{ el.innerHTML = '<p class="fl-loading">Could not load this job.</p>'; return; }}
  const d = await res.json();
  const actions = (NEXT[d.status] || []).map(([next, label]) =>
    `<button onclick="updateStatus('${{next}}')">${{label}}</button>`
  ).join('');
  el.innerHTML = `
    <p><a href="/driver" class="fl-back">← Your jobs</a></p>
    <h2 style="margin-bottom:.25rem;">${{d.org_name}}</h2>
    <span class="fl-badge fl-badge-blue">${{d.status.replace('_',' ')}}</span>
    <div class="fl-detail-card" style="margin-top:1rem;">
      <div class="fl-detail-row"><span class="fl-detail-label">Customer</span><span>${{d.customer_phone}}</span></div>
      <div class="fl-detail-row"><span class="fl-detail-label">Pickup</span><span>${{d.pickup_lat.toFixed(4)}}, ${{d.pickup_lng.toFixed(4)}}</span></div>
      <div class="fl-detail-row"><span class="fl-detail-label">Dropoff</span><span>${{d.dropoff_lat.toFixed(4)}}, ${{d.dropoff_lng.toFixed(4)}}</span></div>
    </div>
    <div class="fl-actions">${{actions}}</div>`;

  if (!mapDrawn) {{
    drawMap(d.map);
    mapDrawn = true;
  }} else if (d.driver_lat != null) {{
    moveDriverMarker(d.driver_lat, d.driver_lng);
  }}

  if (IN_PROGRESS.includes(d.status)) {{
    startLocationSharing();
    if (pollId === null) pollId = setInterval(pollDriverPosition, 5000);
  }} else {{
    if (watchId !== null) {{ navigator.geolocation.clearWatch(watchId); watchId = null; }}
    if (pollId !== null) {{ clearInterval(pollId); pollId = null; }}
  }}
}}

async function pollDriverPosition() {{
  const res = await fetch(`/driver/delivery/${{deliveryId}}/data`, {{headers: {{'X-Telegram-Init-Data': tg.initData}}}});
  if (!res.ok) return;
  const d = await res.json();
  if (d.driver_lat != null) moveDriverMarker(d.driver_lat, d.driver_lng);
}}

function moveDriverMarker(lat, lng) {{
  if (driverMarker) {{
    driverMarker.setLngLat([lng, lat]);
  }} else if (map) {{
    driverMarker = new maplibregl.Marker({{color: '#1565c0'}}).setLngLat([lng, lat]).setPopup(new maplibregl.Popup().setText('Driver')).addTo(map);
  }}
}}

function drawMap(m) {{
  map = new maplibregl.Map({{container: 'map', style: '{style_url}', center: [m.center[1], m.center[0]], zoom: 13}});
  map.addControl(new maplibregl.NavigationControl());
  (m.markers || []).forEach(mk => {{
    const marker = new maplibregl.Marker({{color: mk.color || '#3388ff'}}).setLngLat([mk.lng, mk.lat]).setPopup(mk.label ? new maplibregl.Popup().setText(mk.label) : undefined).addTo(map);
    if (mk.label === 'Driver') driverMarker = marker;
  }});
  if (m.route && m.route.length > 1) {{
    map.on('load', () => {{
      map.addSource('fastlink-route', {{type: 'geojson', data: {{type: 'Feature', properties: {{}}, geometry: {{type: 'LineString', coordinates: m.route}}}}}});
      map.addLayer({{id: 'fastlink-route-line', type: 'line', source: 'fastlink-route', paint: {{'line-color': '#3388ff', 'line-width': 4}}}});
    }});
  }}
  // Telegram's viewport animates open (tg.expand()); the map can init before it settles.
  setTimeout(() => map.resize(), 300);
  tg.onEvent('viewportChanged', () => map.resize());
}}

function startLocationSharing() {{
  if (watchId !== null || !navigator.geolocation) return;
  watchId = navigator.geolocation.watchPosition(
    pos => {{
      fetch(`/driver/delivery/${{deliveryId}}/location`, {{
        method: 'POST',
        headers: {{'X-Telegram-Init-Data': tg.initData, 'Content-Type': 'application/json'}},
        body: JSON.stringify({{lat: pos.coords.latitude, lng: pos.coords.longitude}}),
      }});
    }},
    err => console.error('geolocation error', err),
    {{enableHighAccuracy: true, maximumAge: 10000, timeout: 10000}}
  );
}}

async function updateStatus(next) {{
  const res = await fetch(`/driver/delivery/${{deliveryId}}/status`, {{
    method: 'POST',
    headers: {{'X-Telegram-Init-Data': tg.initData, 'Content-Type': 'application/json'}},
    body: JSON.stringify({{status: next}}),
  }});
  if (res.ok) {{ load(); }} else {{ alert('Could not update status.'); }}
}}
load();
</script>"""
    return HTMLResponse(html)


@rt("/driver/delivery/{delivery_id}/data")
def driver_delivery_data(delivery_id: int, req):
    try:
        driver = _resolve_driver(req)
    except InvalidInitData as e:
        return JSONResponse({"error": str(e)}, status_code=403)
    delivery = get_delivery_detail(db, delivery_id)
    if delivery is None or delivery["driver_id"] != driver["id"]:
        return JSONResponse({"error": "not found"}, status_code=404)
    return {**delivery, "map": _delivery_map_data(delivery)}


@rt("/driver/delivery/{delivery_id}/location", methods=["POST"])
async def driver_delivery_location(delivery_id: int, req):
    try:
        driver = _resolve_driver(req)
    except InvalidInitData as e:
        return JSONResponse({"error": str(e)}, status_code=403)
    body = await req.json()
    try:
        update_driver_location(db, delivery_id, driver["id"], body["lat"], body["lng"])
    except DeliveryError as e:
        db.conn.rollback()
        return JSONResponse({"error": str(e)}, status_code=400)
    except Exception:
        log.exception("driver_delivery_location failed")
        db.conn.rollback()
        return JSONResponse({"error": "internal error"}, status_code=500)
    return {"ok": True}


@rt("/driver/delivery/{delivery_id}/status", methods=["POST"])
async def driver_delivery_status(delivery_id: int, req):
    try:
        driver = _resolve_driver(req)
    except InvalidInitData as e:
        return JSONResponse({"error": str(e)}, status_code=403)
    body = await req.json()
    try:
        new_status = set_delivery_status(db, delivery_id, driver["id"], body.get("status", ""))
    except DeliveryError as e:
        db.conn.rollback()
        return JSONResponse({"error": str(e)}, status_code=400)
    except Exception as e:
        log.exception("driver_delivery_status failed")
        db.conn.rollback()
        return JSONResponse({"error": "internal error"}, status_code=500)
    return {"status": new_status}


# ---------------------------------------------------------------------------
# Customer tracking page — a plain browser page, not Telegram. Auth is the
# signed, disposable token in the query string; see brief section 6b.
# ---------------------------------------------------------------------------

TERMINAL_STATUSES = {"delivered"}


@rt("/track/{delivery_id}")
def track_delivery(delivery_id: int, token: str = ""):
    try:
        signed_id = verify_tracking_token(token)
    except InvalidTrackingToken:
        return _shell("FastLink Tracking", H1("Tracking"), P("This tracking link is invalid."), home_href=None)
    if signed_id != delivery_id:
        return _shell("FastLink Tracking", H1("Tracking"), P("This tracking link is invalid."), home_href=None)

    delivery = get_delivery_detail(db, delivery_id)
    if delivery is None:
        return _shell("FastLink Tracking", H1("Tracking"), P("This tracking link is invalid."), home_href=None)
    if delivery["status"] in TERMINAL_STATUSES:
        return _shell(
            "FastLink Tracking", H1("Tracking"), P("This delivery is complete. This tracking link has expired."),
            home_href=None,
        )

    map_data = _delivery_map_data(delivery)
    return _shell(
        f"Tracking delivery #{delivery_id}",
        H1(f"Delivery #{delivery_id}"),
        P(_icon("check-circle", 18), " Delivered! Thanks for using FastLink.", id=f"delivered-banner-{delivery_id}",
          style="color:var(--fl-success);font-weight:700;display:flex;align-items:center;gap:.4rem;", hidden=True),
        _status_stepper(delivery["status"], id=f"stepper-{delivery_id}"),
        Div(
            P(f"Organisation: {delivery['org_name']}", style="margin:0 0 .25rem;"),
            P(f"Driver: {delivery['driver_name']}" if delivery["driver_name"] else "Driver: not yet assigned",
              id=f"driver-name-{delivery_id}",
              style="margin:0;color:var(--fl-muted);" if not delivery["driver_name"] else "margin:0;"),
            style="margin-bottom:1.5rem;",
        ),
        Div(
            MapLibreMap(
                f"map-{delivery_id}", map_data["center"], zoom=13, markers=map_data["markers"], route=map_data["route"],
                live_url=f"/track/{delivery_id}/location?token={token}",
            ),
            cls="fl-map-wrap",
        ),
        Script(f"""
(function() {{
  const STEPS = {json.dumps(DELIVERY_STEPS)};
  const stepper = document.getElementById('stepper-{delivery_id}');
  const driverName = document.getElementById('driver-name-{delivery_id}');
  const banner = document.getElementById('delivered-banner-{delivery_id}');
  async function poll() {{
    try {{
      const res = await fetch('/track/{delivery_id}/state?token={token}');
      if (!res.ok) return;
      const d = await res.json();
      if (!d) return;
      const idx = STEPS.indexOf(d.status);
      if (stepper) {{
        stepper.querySelectorAll('.fl-step').forEach((li, i) => {{
          li.className = 'fl-step ' + (i < idx ? 'fl-step-done' : i === idx ? 'fl-step-current' : 'fl-step-upcoming');
        }});
      }}
      if (driverName) driverName.textContent = d.driver_name ? ('Driver: ' + d.driver_name) : 'Driver: not yet assigned';
      if (d.status === 'delivered') {{
        if (banner) banner.hidden = false;
        clearInterval(pollId);
      }}
    }} catch (e) {{ console.error('tracking poll failed', e); }}
  }}
  const pollId = setInterval(poll, 5000);
}})();
"""),
        home_href=None,
    )


@rt("/track/{delivery_id}/state")
def track_delivery_state(delivery_id: int, token: str = ""):
    "Polled every 5s by the tracking page to refresh status + driver name in place (the map already polls `/location` separately for the marker)."
    try:
        signed_id = verify_tracking_token(token)
    except InvalidTrackingToken:
        return JSONResponse(None)
    if signed_id != delivery_id:
        return JSONResponse(None)
    delivery = get_delivery_detail(db, delivery_id)
    if delivery is None:
        return JSONResponse(None)
    return JSONResponse({"status": delivery["status"], "driver_name": delivery["driver_name"]})


@rt("/track/{delivery_id}/location")
def track_delivery_location(delivery_id: int, token: str = ""):
    try:
        signed_id = verify_tracking_token(token)
    except InvalidTrackingToken:
        return JSONResponse(None)
    if signed_id != delivery_id:
        return JSONResponse(None)
    delivery = get_delivery_detail(db, delivery_id)
    if delivery is None or delivery.get("driver_lat") is None:
        return JSONResponse(None)
    return JSONResponse({"lat": delivery["driver_lat"], "lng": delivery["driver_lng"]})


# ---------------------------------------------------------------------------
# AI dispatcher — explicitly out of scope for the 2-week build (brief section
# 1). This endpoint exists only to document the intended contract for the
# eventual Dify/FastMCP-backed natural-language dispatcher, so the interface
# it needs to satisfy is settled now without implementing any agent behavior.
# ---------------------------------------------------------------------------


@rt("/dispatch/interpret", methods=["POST"])
async def dispatch_interpret(req):
    body = await req.json()
    return {
        "status": "not_implemented",
        "note": (
            "AI-assisted dispatch is out of scope for the 2-week build (see "
            "FastLink_Build_Brief.md section 1). This endpoint documents the intended "
            "contract only — it does not call Dify/FastMCP or interpret `instruction`."
        ),
        "received": {"org_id": body.get("org_id"), "instruction": body.get("instruction")},
        "intended_response_shape": {
            "action": "assign_delivery | create_delivery | reassign_delivery | unknown",
            "confidence": 0.0,
            "delivery_id": None,
            "driver_id": None,
            "clarification_needed": None,
        },
    }


def _notify(chat_id, text, **kwargs):
    """send_message that never raises — a Telegram-API-side failure (blocked bot,
    rate limit, deleted chat) must not turn an already-handled application error
    into an unhandled 500 for the webhook caller."""
    try:
        send_message(chat_id, text, **kwargs)
    except Exception:
        log.exception("failed to notify chat_id=%s", chat_id)


@rt("/telegram/webhook", methods=["POST"])
async def telegram_webhook(req):
    update = await req.json()
    msg = update.get("message")
    if not msg:
        return {"ok": True}

    chat_id = msg["chat"]["id"]
    text = msg.get("text", "")

    try:
        if text.startswith("/start"):
            parts = text.split(maxsplit=1)
            token = parts[1].strip() if len(parts) > 1 else None
            if not token:
                _notify(
                    chat_id, "Welcome to FastLink! You'll need an invite link from an organisation to get started."
                )
                return {"ok": True}
            from_user = msg.get("from", {})
            name = " ".join(
                filter(None, [from_user.get("first_name"), from_user.get("last_name")])
            ) or from_user.get("username")
            try:
                org_name = accept_invite(db, token, from_user.get("id"), name)
                _notify(
                    chat_id, f"You're now linked with {org_name} on FastLink. You'll receive delivery jobs here."
                )
            except OnboardingError as e:
                _notify(chat_id, str(e))
        else:
            _notify(chat_id, "Hello from FastLink!")
    except Exception:
        log.exception("telegram_webhook failed")
        db.conn.rollback()
        _notify(chat_id, "Something went wrong on our end — please try again.")

    return {"ok": True}


if __name__ == "__main__":
    serve()
