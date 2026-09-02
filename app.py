import base64
import logging
import os

from dotenv import load_dotenv
from fasthtml.common import (
    A,
    Beforeware,
    Button,
    Form,
    H2,
    Input,
    Option,
    P,
    Select,
    Table,
    Td,
    Th,
    Titled,
    Tr,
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
    set_delivery_status,
    update_driver_location,
)
from fastlink.geoapify import get_route
from fastlink.maplibre import MAPLIBRE_HEAD, MapLibreMap, map_style_url
from fastlink.models import init_db
from fastlink.onboarding import OnboardingError, accept_invite, create_invite, revoke_membership
from fastlink.telegram import InvalidInitData, send_message, verify_init_data
from fastlink.tracking_token import InvalidTrackingToken, verify_tracking_token

load_dotenv()
log = logging.getLogger("fastlink")


def _dashboard_auth(req):
    "HTTP Basic Auth for the org dashboard only — the Mini App, tracking page, and webhook have their own auth."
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
        "Authentication required", status_code=401, headers={"WWW-Authenticate": 'Basic realm="FastLink Dashboard"'}
    )


dashboard_auth = Beforeware(_dashboard_auth, skip=[r"/telegram/webhook", r"/driver.*", r"/track.*", r"/dispatch.*"])

app, rt = fast_app(before=dashboard_auth)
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
def index():
    orgs = db.t.organisation()
    rows = [Tr(Td(A(o.name, href=f"/orgs/{o.id}"))) for o in orgs]
    return Titled(
        "FastLink",
        H2("Organisations"),
        Table(*rows) if rows else P("No organisations yet."),
        H2("Add an organisation"),
        Form(
            Input(name="name", placeholder="Organisation name", required=True),
            Input(name="contact_phone", placeholder="Contact phone"),
            Button("Create", type="submit"),
            method="post",
            action="/orgs",
        ),
    )


@rt("/orgs", methods=["POST"])
def create_org(name: str, contact_phone: str = ""):
    org = db.t.organisation.insert({"name": name, "contact_phone": contact_phone or None})
    return RedirectResponse(f"/orgs/{org.id}", status_code=303)


@rt("/orgs/{org_id}")
def org_detail(org_id: int, error: str = ""):
    org = db.t.organisation[org_id]
    memberships = _memberships_for_org(org_id)
    membership_rows = [
        Tr(
            Td(m["name"] or "(unnamed)"),
            Td(m["phone_number"]),
            Td(m["status"]),
            Td(
                Form(
                    Button("Revoke", type="submit"),
                    method="post",
                    action=f"/orgs/{org_id}/memberships/{m['id']}/revoke",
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
            Td(d["status"]),
            Td(d["driver_name"] or "(unassigned)"),
        )
        for d in deliveries
    ]

    return Titled(
        org.name,
        P(A("← All organisations", href="/")),
        P(error, style="color:red") if error else "",
        H2("Drivers"),
        Table(Tr(Th("Name"), Th("Phone"), Th("Status"), Th("")), *membership_rows)
        if membership_rows
        else P("No drivers invited yet."),
        H2("Invite a driver"),
        Form(
            Input(name="driver_phone", placeholder="+233..."),
            Button("Send invite", type="submit"),
            method="post",
            action=f"/orgs/{org_id}/invite",
        ),
        H2("Deliveries"),
        Table(Tr(Th("ID"), Th("Customer"), Th("Status"), Th("Driver")), *delivery_rows)
        if delivery_rows
        else P("No deliveries yet."),
        H2("Create a delivery"),
        Form(
            Input(name="customer_phone", placeholder="Customer phone (+233...)", required=True),
            Input(name="pickup_lat", placeholder="Pickup latitude", type="number", step="any", required=True),
            Input(name="pickup_lng", placeholder="Pickup longitude", type="number", step="any", required=True),
            Input(name="dropoff_lat", placeholder="Dropoff latitude", type="number", step="any", required=True),
            Input(name="dropoff_lng", placeholder="Dropoff longitude", type="number", step="any", required=True),
            Select(
                *[Option(f"{d['name'] or d['phone_number']}", value=str(d["id"])) for d in active_drivers],
                name="driver_id",
            )
            if active_drivers
            else P("No active drivers to assign — invite one first."),
            Button("Create and assign", type="submit") if active_drivers else "",
            method="post",
            action=f"/orgs/{org_id}/deliveries",
        ),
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
    pickup_lat: float,
    pickup_lng: float,
    dropoff_lat: float,
    dropoff_lng: float,
    driver_id: int,
):
    try:
        delivery_id = create_delivery(db, org_id, customer_phone, pickup_lat, pickup_lng, dropoff_lat, dropoff_lng)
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
        return Titled("FastLink", P("No such delivery for this organisation."))
    map_data = _delivery_map_data(delivery)
    return Titled(
        f"Delivery #{delivery_id}",
        P(A("← Back", href=f"/orgs/{org_id}")),
        P(f"Status: {delivery['status']}"),
        P(f"Customer: {delivery['customer_phone']}"),
        P(f"Driver: {delivery['driver_name']}") if delivery["driver_name"] else P("Driver: not yet assigned"),
        MapLibreMap(
            f"map-{delivery_id}", map_data["center"], zoom=13, markers=map_data["markers"], route=map_data["route"],
            live_url=f"/orgs/{org_id}/deliveries/{delivery_id}/location",
        ),
    )


@rt("/orgs/{org_id}/deliveries/{delivery_id}/location")
def org_delivery_location(org_id: int, delivery_id: int):
    delivery = get_delivery_detail(db, delivery_id)
    if delivery is None or delivery["org_id"] != org_id or delivery.get("driver_lat") is None:
        return JSONResponse(None)
    return JSONResponse({"lat": delivery["driver_lat"], "lng": delivery["driver_lng"]})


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


_MINI_APP_HEAD = '<script src="https://telegram.org/js/telegram-web-app.js"></script>'


@rt("/driver")
def driver_home():
    html = f"""{_MINI_APP_HEAD}
<div id="app">Loading…</div>
<script>
const tg = window.Telegram.WebApp;
tg.ready(); tg.expand();
async function load() {{
  const res = await fetch('/driver/api/jobs', {{headers: {{'X-Telegram-Init-Data': tg.initData}}}});
  const el = document.getElementById('app');
  if (!res.ok) {{ el.innerText = 'Could not load your jobs.'; return; }}
  const jobs = await res.json();
  if (jobs.length === 0) {{ el.innerText = 'No open jobs right now.'; return; }}
  el.innerHTML = '<h3>Your jobs</h3>' + jobs.map(j =>
    `<div><a href="/driver/delivery/${{j.id}}">#${{j.id}} — ${{j.org_name}} — ${{j.status}}</a></div>`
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
<div id="app">Loading…</div>
<div id="map" style="width:100%;height:300px;"></div>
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
  if (!res.ok) {{ el.innerText = 'Could not load this job.'; return; }}
  const d = await res.json();
  const actions = (NEXT[d.status] || []).map(([next, label]) =>
    `<button onclick="updateStatus('${{next}}')">${{label}}</button>`
  ).join(' ');
  el.innerHTML = `
    <p><a href="/driver">← Your jobs</a></p>
    <h2>${{d.org_name}}</h2>
    <p>Status: ${{d.status}}</p>
    <p>Customer: ${{d.customer_phone}}</p>
    <p>Pickup: ${{d.pickup_lat.toFixed(4)}}, ${{d.pickup_lng.toFixed(4)}}</p>
    <p>Dropoff: ${{d.dropoff_lat.toFixed(4)}}, ${{d.dropoff_lng.toFixed(4)}}</p>
    <div>${{actions}}</div>`;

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
        return Titled("FastLink Tracking", P("This tracking link is invalid."))
    if signed_id != delivery_id:
        return Titled("FastLink Tracking", P("This tracking link is invalid."))

    delivery = get_delivery_detail(db, delivery_id)
    if delivery is None:
        return Titled("FastLink Tracking", P("This tracking link is invalid."))
    if delivery["status"] in TERMINAL_STATUSES:
        return Titled("FastLink Tracking", P("This delivery is complete. This tracking link has expired."))

    map_data = _delivery_map_data(delivery)
    return Titled(
        f"Tracking delivery #{delivery_id}",
        P(f"Status: {delivery['status']}"),
        P(f"Organisation: {delivery['org_name']}"),
        P(f"Driver: {delivery['driver_name']}") if delivery["driver_name"] else P("Driver: not yet assigned"),
        MapLibreMap(
            f"map-{delivery_id}", map_data["center"], zoom=13, markers=map_data["markers"], route=map_data["route"],
            live_url=f"/track/{delivery_id}/location?token={token}",
        ),
    )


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
