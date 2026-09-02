# FastLink — Progress

Tracking actual progress against the 14-day sequence in `FastLink_Build_Brief.md`. Update this as work lands — don't let it drift from reality.

## Decisions locked in

- **Project location**: `~/fastlink`
- **SMS provider**: [TextBee](https://textbee.dev) (Android-gateway based) — account + device already set up
- **Telegram bot**: single bot, token from BotFather, role differentiated at `/start` (not yet implemented)
- **Hosting for webhooks (dev)**: ngrok, reserved static domain `https://cinema-caterer-retract.ngrok-free.dev`, tunnels to local port 5001
- **DB library**: `fastsql` (Postgres-native, dataclass-first, same idiom as `fastlite`) — `fastlite` itself was considered but is SQLite-only and can't do PostGIS
- **Package workflow**: nbdev3, notebooks in `nbs/`, exported modules in `fastlink/`
- **Timestamps** stored as ISO-8601 text (not native `TIMESTAMPTZ`) — matches fastsql's simple type mapping (int/str/bool/float only); acceptable for a 2-week MVP
- **Local Postgres**: role `fastlink`, database `fastlink`, PostGIS 3 installed and enabled
- **Driver working UI**: a Telegram Mini App (WebApp), not chat-only — job details/accept/reject/map render as a FastHTML page opened inside Telegram. Mini App access itself is tied to the driver's Telegram identity (`initData` HMAC verification), not to any one org — once a driver has done `/start` once, they keep app access indefinitely. Per-org revocation removes that org's jobs/visibility from the app, it does not lock the driver out of the app (they may still be active with other orgs). See brief section 6a.
- **Customer tracking UI**: a plain browser page (`/track/<delivery_id>?token=...`) linked from the status SMS — customers aren't assumed to use Telegram at all. Auth via a signed token in the URL, no login. See brief section 6b.

## Day 1–2 — Foundations: DONE

- [x] Repo scaffolded: `uv` for env/deps (Python 3.12), nbdev3 for the literate module workflow
- [x] Postgres 18 + PostGIS running locally; `fastlink` role/db created
- [x] `fastlink.db.get_db()` — cached `fastsql.Database` connection from `DATABASE_URL`
- [x] Core data model migrated: `organisation`, `driver`, `org_driver_membership`, `invite`, `delivery`, `delivery_event`, `driver_location` — dataclasses in `nbs/01_models.ipynb` → `fastlink/models.py`, geometry columns/FKs/constraints layered on via idempotent raw SQL in `init_db()` (fastsql's dataclass API can't express PostGIS types or foreign keys directly)
- [x] TextBee account confirmed working — test SMS sent and delivered
- [x] Telegram bot created via BotFather; webhook wired to a FastHTML `/telegram/webhook` endpoint that replies "Hello from FastLink!" — confirmed round-trip through ngrok

### Files of note
- `app.py` — FastHTML server entrypoint (not nbdev-managed)
- `nbs/00_db.ipynb`, `nbs/01_models.ipynb`, `nbs/02_sms.ipynb`, `nbs/03_telegram.ipynb` — source of truth; run `nbdev-export` after editing to regenerate `fastlink/*.py`
- `.env` — real secrets, gitignored. `.env.example` documents the required keys.
- `migrations` are handled inline in `models.init_db()`, not a separate SQL migrations directory (kept lean given fastsql's `db.create(..., checkfirst=True)` is already idempotent)

## Day 3–5 — Onboarding handshake: DONE

This was the hardest part and the thesis's core research contribution.

- [x] Org dashboard (`app.py`): create org, add driver by phone number → generates `invite` row + SMS. Minimal server-rendered forms, no auth yet (Day 11-12).
- [x] Invite token: `fastlink.invite_token` — HMAC-SHA256 (truncated to 16 bytes) over `invite_id` + expiry, packed as 24 raw bytes → 32-char base64url string, well under Telegram's 64-char/`[A-Za-z0-9_-]+` limit for the `start` deep-link param
- [x] `fastlink.onboarding.create_invite` / `accept_invite` / `revoke_membership` — get-or-create driver by phone at invite time (so `telegram_id` stays null until accept), membership upserted as `invited` at invite time and `active` at accept time via `ON CONFLICT (org_id, driver_id)`
- [x] Telegram `/start <token>` handler in `app.py`'s webhook: decodes token, links driver's real `telegram_id`, activates membership, marks invite consumed
- [x] Revocation: dashboard "Revoke" button → `revoke_membership`, enforced org-scoped (verified a second org cannot revoke another org's membership)
- [x] End-to-end test with a real phone (+233532945434) and the real bot: SMS → tapped link → `/start <token>` → driver linked, membership active, invite consumed, dashboard shows "active" with a Revoke button. Revoke tested live; double-accept-after-revoke correctly rejected without resurrecting the membership.

### Bugs hit and fixed during this pass
- **`driver.telegram_id` as `INTEGER` overflowed on a real Telegram user id** (`NumericValueOutOfRange` — Telegram ids exceed 32-bit signed range). Fixed in two places, not one: the live column needed `ALTER ... TYPE BIGINT`, *and* `fastsql`'s `db.create()` rebuilds the in-process SQLAlchemy column as `Integer` from the dataclass on every `init_db()` call regardless of the DB's real type, so the generated SQL kept casting `::INTEGER` even after the column itself was widened. Fixed by patching `db.t.driver.table.c.telegram_id.type = sa.BigInteger()` right after `db.create(Driver, ...)` in `init_db()` — both fixes now live in `models.py`, not just applied by hand to the live DB.
- **A failed statement permanently wedged the app**: `fastsql.Database` holds one long-lived connection for the process's whole lifetime (no per-request pooling/isolation), and none of its write methods roll back on failure. One `DataError` left the connection in `InFailedSqlTransaction` state, silently breaking *every* subsequent request until the process restarted — this is what made the first `/start` attempt look like "nothing happened." Fixed by wrapping every DB-touching route (webhook + both dashboard POST routes) in try/except that calls `db.conn.rollback()` before returning/replying. Worth remembering for every future route that touches `db`.
- Also learned: Telegram only auto-sends the `start` deep-link payload on a genuinely first-ever chat open. Since this bot already had a chat history from the Day 1-2 hello-world test, re-tapping the SMS link just opened the chat with no payload — testing after that required typing/pasting `/start <token>` manually. Worth remembering when demoing to someone who's already chatted with the bot before.

### Files of note (Day 3-5 additions)
- `nbs/04_invite_token.ipynb` → `fastlink/invite_token.py`
- `nbs/05_onboarding.ipynb` → `fastlink/onboarding.py`
- `app.py` — dashboard routes (`/`, `/orgs`, `/orgs/{id}`, `/orgs/{id}/invite`, `/orgs/{id}/memberships/{id}/revoke`) and the `/start` branch of the webhook handler

## Day 6–8 — Delivery core loop: DONE

- [x] Org dashboard: create delivery (pickup/dropoff as plain lat/lng number inputs — no map picker yet, that's Day 9-10) and assign to an active driver, combined into one form/action for MVP simplicity (`fastlink.delivery.create_delivery` + `assign_driver`, called together from one route)
- [x] Driver Mini App: `/driver` (a driver's open jobs across every org they're active with) and `/driver/delivery/{id}` (detail + accept/reject/status buttons), `initData` HMAC-verified on every request
- [x] `delivery_event` populated on every status change (`assigned`, `accepted`/`rejected`, `picked_up`, `en_route`, `delivered`) via `fastlink.delivery._log_event`
- [x] Customer SMS on `assigned`/`en_route`/`delivered`, each with a signed `/track/<delivery_id>?token=...` link. Verified disposable: the page refuses a valid, correctly-signed token once the delivery's own status is `delivered`
- [x] `/track/<delivery_id>` browser page: read-only status, no login, token secret domain-separated from the invite token (`fastlink.tracking_token`, HMAC-derived from `INVITE_TOKEN_SECRET` rather than a new required env var)
- [x] End-to-end tested against the real bot/phone across three deliveries: full status walk (assigned → accepted → picked_up → en_route → delivered), invalid-transition rejection, driver-mismatch rejection on the Mini App API, and the tracking page's three failure modes (bad token, delivery-id/token mismatch, terminal-status disposal)

### Design deviation from the brief: no `sendData`/`web_app_data`, direct authenticated fetch instead
Brief section 6a originally described `Telegram.WebApp.sendData()` + a `web_app_data` webhook update for driver actions. Implemented differently: the Mini App shell page's JS calls `fetch()` directly against `/driver/delivery/{id}/data` and `/driver/delivery/{id}/status`, sending `initData` as an `X-Telegram-Init-Data` header, verified server-side on every call. Reason: `sendData`+`close()` is designed for a single-decision picker that closes immediately after one choice; this Mini App is an always-open, multi-job home view (`/driver` lists every open job across orgs) where the driver moves a delivery through several sequential states without the app closing — direct authenticated API calls fit that shape, `sendData` doesn't. `verify_init_data` (`fastlink.telegram`) still implements Telegram's real HMAC validation algorithm, so the security property (every request cryptographically proven to come from that driver's live Telegram session) is unchanged from what the brief intended.

### Bugs hit and fixed during this pass
- **`db.create()`'s `extend_existing=True` silently pulls in previously-reflected columns fastsql doesn't know about.** `Database.__init__` reflects the *entire* live table (including `pickup_point`/`dropoff_point`/`location`/`point`, the geometry columns added by raw SQL, reflected as `NullType`) before `init_db()` runs. `db.create(Delivery, ...)` then merges the dataclass's columns into that already-reflected table instead of replacing it, so `RETURNING *` on any `db.t.delivery.insert()/.update()` includes the geometry columns — and `_row_to_obj` crashes trying to construct `Delivery(**data)` with a `pickup_point` kwarg the dataclass doesn't declare. Same for `delivery_event`/`location` and `driver_location`/`point`. Fixed by unbinding `.cls` for exactly those three tables at the end of `init_db()` (`db.t.delivery.cls = None`, etc.) — nothing in `fastlink.delivery` relies on dataclass-typed returns from them anyway, so fastsql just hands back plain dicts instead of trying (and failing) to build the dataclass. Any *new* geometry-bearing table needs the same treatment.
- **`FastHTML` auto-converts a returned `dict` to `JSONResponse`, but *not* a plain `list`** — a bare `list[dict]` return gets `str()`-stringified into an `HTMLResponse` instead (silently wrong content-type and body, not an error). Fixed by wrapping list-returning JSON endpoints (`/driver/api/jobs`) in `JSONResponse(...)` explicitly. Anything returning a bare list from a FastHTML route needs this — dict returns are fine as-is.
- **Editing `.env` after the app has already started doesn't take effect on a code-triggered reload**, only on a full process restart. `python-dotenv`'s `load_dotenv()` never overrides a key already present in `os.environ`. Uvicorn's `--reload` supervisor process is the *original* `nohup`'d process and stays alive across every WatchFiles-triggered reload; each reloaded worker is spawned via `multiprocessing`, which snapshots the supervisor's `os.environ` at spawn time. So if a key existed (even as `""`) in `.env` the very first time the app was launched, every later code-reload keeps re-inheriting that stale value from the supervisor, no matter how many times the file is fixed afterward — only killing the whole process tree and relaunching re-reads the file from a clean slate. This is exactly what happened with `PUBLIC_BASE_URL`: it was blank in `.env` at the app's very first launch (before ngrok was up), got permanently cached empty in the supervisor, and every delivery-notification SMS sent through the running app kept rendering a bare `/track/1?token=...` path with no domain until the process was fully restarted. **Rule of thumb: changing an existing `.env` value requires a full app restart; adding a brand-new key is fine on the next reload.**
- **TextBee (Android-phone SMS gateway) had a run of transient "Failed ... SMS failed on device" deliveries mid-session.** Isolated systematically (varying: no link / common domain / ngrok domain / path-only / query-string / the exact failing token) — every variant, including the literal failing message resent verbatim, succeeded once retried. Concluded it was transient device/SIM/signal flakiness around a recharge, not a deterministic content-based carrier block on the ngrok domain or on the token's characters. Worth a mention in the thesis's limitations/reliability discussion: a single physical-phone SMS gateway has no delivery guarantee or retry built in — a production version would want at least a retry-once-on-failure policy, which is out of scope for the 2-week build itself.

### Files of note (Day 6-8 additions)
- `nbs/06_tracking_token.ipynb` → `fastlink/tracking_token.py`
- `nbs/07_delivery.ipynb` → `fastlink/delivery.py`
- `nbs/03_telegram.ipynb` extended with `verify_init_data`/`InvalidInitData`
- `app.py` — delivery section on the org dashboard, `/driver`, `/driver/delivery/{id}` (+ `/data`, `/status`), `/track/{id}`

## Day 9–10 — Location + map: DONE

- [x] Driver location capture via the Mini App's browser geolocation API (`navigator.geolocation.watchPosition`), not Telegram live-location sharing — chosen because it reuses the same `initData`-authenticated fetch pattern already built for status updates, rather than adding a second parallel auth/data path for handling `edited_message` live-location updates in the webhook. Only active while a delivery is `accepted`/`picked_up`/`en_route`; stops automatically once `delivered`. Upserts into `driver_location` (PostGIS point), keyed on `(driver_id, org_id)` per the brief's latest-position design.
- [x] `fastlink.maplibre.MapLibreMap` — reusable FastHTML component (module named `fastlink.maplibre`, not `fastlink.components.map` as the brief's example suggested — flat naming to match every other module in the project rather than introducing a subpackage for one component). Basemap tiles are Geoapify's `osm-bright` style (falls back to MapLibre's free demo style if `GEOAPIFY_API_KEY` isn't set), not the plain demo style originally used.
- [x] Wired into the org dashboard (`/orgs/{org_id}/deliveries/{delivery_id}`, new detail page), the driver Mini App, and the customer tracking page. Each shows pickup/dropoff/driver markers plus a Geoapify route line between pickup and dropoff.
- [x] Live-updating driver marker: the dashboard and tracking pages poll a small `{lat,lng}`-only JSON endpoint every 5s and move the marker via `Marker.setLngLat()` rather than redrawing the whole map; the Mini App's own map does the same against its existing `/data` endpoint. Confirmed live on a real device — moving the phone updates the marker on both the dashboard (browser) and the Mini App (Telegram WebView) within seconds.
- [x] Tracking-page location endpoint re-verifies the signed tracking token (same as the main page) before returning any position — confirmed a bad/mismatched token gets `null`, not real coordinates.

### Deferred to a later polish pass (not blocking Day 9-10, noted for when we come back to it)
- **Progress-aware routing**: right now the route line is always static pickup→dropoff, drawn once. Agreed direction for later: before acceptance, show only the driver/pickup/dropoff markers with no route; once `accepted`, draw the route from the driver's *current* live position to pickup; once `picked_up`, redraw it from the driver's current position to dropoff. This means the route needs to become one of the things that updates on the live-poll cycle (recomputed from Geoapify against the driver's latest position, not just drawn once at page load), touching `_delivery_map_data`, the two location-poll endpoints (`/orgs/.../location`, `/track/.../location`), and the Mini App's own poll — bigger than a one-line change, correctly deferred rather than rushed.

### Bugs hit and fixed during this pass
- **MapLibre initialized in a `display:none` container, sized 0×0.** The Mini App's map div started hidden and was only unhidden immediately before constructing `new maplibregl.Map(...)` in the same synchronous tick — the browser hadn't reflowed yet, so MapLibre read a zero-size container and rendered broken/blank. Fixed by never hiding the map container at all (an empty box while loading is fine UX) rather than trying to sequence the show/init more carefully.
- **The Mini App's map used a hand-written copy of the map-init JS with the old hardcoded MapLibre demo-tiles style URL**, never updated when the Geoapify style was added to `fastlink.maplibre` — because the Mini App is a raw HTML string template (initData only exists client-side, so it can't be a server-rendered FastHTML component tree like the dashboard/tracking pages), its map JS is a separate hand-rolled copy, not a call into `maplibre_script()`. Fixed by exporting `map_style_url()` from `fastlink.maplibre` and interpolating it into the Mini App's template at render time (that part doesn't depend on live delivery data, only on `GEOAPIFY_API_KEY`, so it's safe to resolve server-side even though the rest of the page's data loads client-side). **Any future change to the shared map JS needs to be applied in both places** — `fastlink/maplibre.py` and the Mini App template in `app.py` — until/unless the Mini App page is refactored to not hand-roll its own copy.
- **The Mini App's map never updated the driver marker at all** — only the dashboard and tracking pages got live-polling wired in initially; the driver's own map was a one-time snapshot render with no ongoing refresh. Fixed by adding the same poll-and-move pattern (reusing the existing `/driver/delivery/{id}/data` endpoint rather than a new one) with its own 5s `setInterval`, mirroring the dashboard/tracking pages' approach.
- **Telegram's WebView viewport can still be animating (`tg.expand()`) when the map first paints**, occasionally leaving MapLibre with a stale size even after the `display:none` fix. Added a `setTimeout(() => map.resize(), 300)` plus a `tg.onEvent('viewportChanged', () => map.resize())` listener as a safety net, a known pattern for maps inside Telegram Mini Apps.

### Files of note (Day 9-10 additions)
- `nbs/08_maplibre.ipynb` → `fastlink/maplibre.py`
- `nbs/09_geoapify.ipynb` → `fastlink/geoapify.py`
- `nbs/07_delivery.ipynb` extended with `update_driver_location`, and `get_delivery_detail` now left-joins `driver_location`
- `app.py` — `/orgs/{org_id}/deliveries/{delivery_id}` (+ `/location`), `/track/{id}/location`, `/driver/delivery/{id}/location`, map wiring on all three delivery-viewing pages

## Day 11–12 — Hardening + AI dispatcher stub: DONE

- [x] Expired invite tokens and double-accepts — already covered by `fastlink.invite_token`/`fastlink.onboarding` since Day 3-5, re-confirmed here rather than re-built
- [x] **Revoked-driver-tries-to-act — this was a real, previously-unguarded gap, not just a re-check.** Found that `set_delivery_status` and `update_driver_location` only checked "is this delivery assigned to you," never "is your membership with this delivery's org still active." A driver revoked mid-delivery could still update status and push location for that org's job. Fixed with a shared `_is_active_member(db, org_id, driver_id)` check in both, plus `list_deliveries_for_driver` now joins `org_driver_membership` and filters `status = 'active'` so a revoked org's jobs disappear from `/driver` entirely. Tested live: revoked driver 1 from org 1 mid-delivery — `/driver/api/jobs` correctly dropped to `[]`, and a status-update attempt correctly returned `"Your access with this organisation has been revoked."` This matches the access-model split from brief section 6a: revocation removes org-scoped data/actions, never revokes the Mini App itself.
- [x] **Also found and fixed while in this area (not explicitly listed, but the same class of gap): reassigning an already-in-progress delivery.** `assign_driver` had no check that the delivery was actually unassigned — an org could silently reassign a delivery mid-flight to a different driver. Now requires `status == 'pending'`, raising `DeliveryError` otherwise. Tested: reassigning an `en_route` delivery is correctly rejected.
- [x] `POST /dispatch/interpret` stub — accepts `{org_id, instruction}`, returns `status: "not_implemented"` plus the intended response shape (`action`/`confidence`/`delivery_id`/`driver_id`/`clarification_needed`) a real Dify/FastMCP-backed version would eventually fill in. Does not call any AI or interpret `instruction` — deliberately, per the brief's scope boundary.
- [x] Basic auth on the org dashboard: HTTP Basic Auth via a `Beforeware` guard (`DASHBOARD_USER`/`DASHBOARD_PASSWORD` in `.env`), applied to everything *except* `/telegram/webhook`, `/driver*`, `/track*`, and `/dispatch*` — those already have their own real auth (initData, signed token, none-needed-for-webhook, none-needed-for-a-stub) and must stay reachable by Telegram/drivers/customers without a dashboard password. Verified all four exemption categories still work unauthenticated while `/` and `/orgs/*` correctly 401 without credentials and 200 with correct ones.

### Files of note (Day 11-12 additions)
- `nbs/07_delivery.ipynb` — `_is_active_member`, membership checks in `set_delivery_status`/`update_driver_location`, membership join in `list_deliveries_for_driver`, pending-only check in `assign_driver`
- `app.py` — `_dashboard_auth`/`dashboard_auth` `Beforeware`, `/dispatch/interpret`

## Day 13–14 — Evaluation + writeup support: DONE

- [x] Manual test pass against Chapter 1's three research questions — full writeup in `EVALUATION.md`, structured to be lifted directly into the thesis Results chapter (design summary + test matrix + captured evidence per RQ)
- [x] RQ1 (establish/revoke authorisation without a native app): re-verified the Day 11-12 revocation guard live, plus an unscripted corroboration — the user revoked org 1's membership from a live dashboard tab mid-evaluation, and the driver's phone kept successfully pushing location updates for a *different* org's delivery immediately afterward, unprompted proof that revocation is org-scoped
- [x] RQ2 (secure Telegram identity linking without prior knowledge): direct evidence run against `verify_invite_token`/`accept_invite`/`verify_init_data` covering malformed/wrong-length/tampered/forged/expired tokens, invite replay, and forged/stale/hashless `initData` — all correctly rejected
- [x] RQ3 (multi-org friction reduction): live demo — same real driver invited by a second organisation, accepted from the same Telegram account with zero reinstall, one driver row ended up `active` in two orgs simultaneously, one Mini App session listed jobs from both at once
- [x] Screenshots/logs/data for the Results chapter — DB snapshots, HTTP evidence, and server logs captured in `EVALUATION.md`; phone screenshots still to be taken by the user (noted as outstanding in that doc)

### Bug found and fixed during this pass
- **A failed Telegram notification could crash the whole webhook.** `telegram_webhook`'s error-reporting path called `send_message(chat_id, "Something went wrong...")` unconditionally; `send_message` calls `raise_for_status()`, so if Telegram itself rejected that notification (unreachable chat, blocked bot, rate limit), the *attempt to report the error* threw its own unhandled exception on top of the original one, turning an already-handled application error (bad/expired/replayed token) into a `500`. Found by driving malformed tokens through the real webhook endpoint rather than only unit-testing the verification functions directly. Fixed with a `_notify()` wrapper in `app.py` that catches and logs `send_message` failures at all three call sites in the handler, instead of letting them propagate. Re-verified: the same malformed/tampered/replayed-token requests now all return `200 {"ok": true}`, with the underlying rejection still logged server-side.

### Files of note (Day 13-14 additions)
- `EVALUATION.md` — the full RQ1-3 evaluation writeup
- `app.py` — `_notify()` helper, used in `telegram_webhook`

## Scope guardrails (from the brief — do not silently expand)

- No AI dispatcher behavior, only the stub/interface
- No multi-org UI (org-switching, cross-org reporting) — data model stays multi-org-aware, demo stays single-org
- No multi-stop route optimization — Geoapify for basic route display only
