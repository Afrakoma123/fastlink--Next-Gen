# FastLink — Build Brief for Claude Code

Hand this file to Claude Code as the first thing it reads in a fresh project folder. It has the stack, the scope actually due in 2 weeks (per the thesis Chapter 1 scope statement), the data model shape, and a day-by-day sequence. Claude Code should treat this as living context — update it as decisions get made, not just read it once.

## 0. What this project is

FastLink is a delivery-management platform for Ghanaian courier/delivery organisations. It solves two problems: (1) organisations have no way to authorise and revoke a driver's ability to act on their behalf, and (2) drivers are forced to install a separate native app per organisation they work with. FastLink's answer: Telegram as the driver interface (no native app install — chat for notifications, a Telegram Mini App for the driver's actual working UI), a plain browser tracking page reached via SMS link for customers (who can't be assumed to use Telegram), a web dashboard for organisations, and an invite handshake that links a driver's Telegram identity to an organisation without knowing that identity in advance.

This is a bachelor's thesis project with a 2-week build deadline, expanding later into a startup. The thesis Chapter 1 already commits to a specific scope — build to that, not beyond it.

## 1. Locked scope (from thesis Chapter 1 — do not silently expand this)

**In scope, must ship:**
- Organisation registration and management (web dashboard)
- Invite-based driver onboarding: org sends SMS with a link → driver taps → opens Telegram → driver accepts once → linked indefinitely until org revokes
- Org-controlled token revocation (only the org that invited a driver can revoke that specific relationship)
- Delivery job assignment and status tracking
- Live location tracking via PostGIS + MapLibre
- SMS notifications to customers who don't use Telegram (delivery status updates, no Telegram required on their end) — includes a link to a browser-based tracking page (section 6b)
- Data model and authorisation logic must be multi-organisation-aware from day one (a driver row can belong to N orgs), **but** the demo itself only needs to run and be evaluated as a **single-organisation deployment**

**Explicitly out of scope for the 2-week build (thesis calls these "future work"):**
- AI-assisted dispatcher (Dify/FastMCP natural-language dispatch) — design the interface/hook point for it, do not implement the agent behavior. This can be a stub endpoint that documents the intended contract.
- Multi-org UI/workflows beyond what the data model already gives you for free — don't build org-switching UX, cross-org reporting, etc.
- Full multi-stop route optimization — geoapify is used for basic route display only, not solving a VRP.

This scope boundary is the single biggest risk-reducer for the 2-week deadline. If Claude Code (or you) starts building the AI dispatcher or multi-org UI before the core loop works, that's scope creep against your own thesis document — flag it and stop.

## 2. Stack (as specified)

- **FastHTML** (Jeremy Howard) — web app framework, Python-based, server-rendered HTML over the wire. Serves the org dashboard, the driver-facing Telegram Mini App pages, and the customer's plain-browser tracking page.
- **Postgres + PostGIS** — datastore, geospatial queries (driver location, delivery routes)
- **FastSQL** (Answer.ai) — data access layer over Postgres, dataclass-first idiom (same philosophy as `fastlite`, but Postgres-native — `fastlite` itself was considered and rejected since it's SQLite-only with no PostGIS support)
- **nbdev** — used for the package/module development workflow (literate, notebook-driven build — exported `.py` modules)
- **Geoapify** — route planning API (basic route display only, not optimization)
- **MapLibre** — map rendering, client-side, reused across the org dashboard, the driver Mini App, and the customer tracking page
- **Telegram Bot API** — driver interface, in two parts: plain chat (notifications, `/start` onboarding handshake) and a **Telegram Mini App / WebApp** (the driver's actual working UI — see section 6a). Customers are *not* assumed to be on Telegram at all — see section 6b.
- **dataclasses** — internal data shapes
- **SMS provider** — **TextBee** (Android-gateway based, self-hosted-friendly, Ghana-reachable) — chosen over Hubtel/mNotify/Twilio; account already set up
- **Dify.ai + FastMCP** — reserved for the AI dispatcher, post-scope for this build; only the interface contract needs designing now

## 3. Decisions made on Day 1 (previously blocking)

1. **SMS provider**: TextBee. Account and device already configured; test message sent and delivered successfully.
2. **Telegram bot architecture**: one bot for everything, driver role determined at first `/start`. Customers never touch the bot — they get plain SMS + a browser link (section 6b).
3. **Hosting for webhooks**: ngrok for local dev, using a reserved static domain (`https://cinema-caterer-retract.ngrok-free.dev`) so the webhook URL doesn't change across restarts. Production hosting (Railway/Fly.io/Render/VPS) still undecided — revisit before Day 13-14 evaluation.
4. **Invite link mechanics**: short-lived signed token (HMAC, `INVITE_TOKEN_SECRET`) in the SMS link (`t.me/<bot>?start=<signed_invite_token>`), decoded on `/start` to identify org + invite record. Not yet implemented (Day 3-5).
5. **Driver working UI**: Telegram Mini App (WebApp), not chat-only — section 6a.
6. **Customer tracking UI**: plain browser page reached via a signed link in the status-update SMS, not Telegram — section 6b.
7. **Driver location capture (Day 9-10)**: the Mini App's browser geolocation API (`watchPosition`), not Telegram's native live-location sharing — reuses the same `initData`-authenticated fetch pattern already built for status updates, instead of adding a second parallel data path (`edited_message.location` webhook handling) for the same purpose.
8. **Map tiles (Day 9-10)**: Geoapify's `osm-bright` style (we already hold a Geoapify key for routing, so one provider covers both), falling back to MapLibre's free demo style if `GEOAPIFY_API_KEY` isn't set.
9. **Route line (Day 9-10)**: currently static pickup→dropoff, drawn once. Agreed direction, deferred rather than built immediately: no route before acceptance (just the driver/pickup/dropoff markers); route from driver's live position → pickup once `accepted`; route from driver's live position → dropoff once `picked_up`. Revisit during hardening/polish.
10. **Dashboard auth (Day 11-12)**: plain HTTP Basic Auth (single shared `DASHBOARD_USER`/`DASHBOARD_PASSWORD`), not a real login/session system — matches "basic auth/access control" as scoped, appropriate for a single-org demo. The Mini App, tracking page, and Telegram webhook are explicitly exempted since they already have their own real auth and must stay reachable without a dashboard password.
11. **AI dispatcher stub (Day 11-12)**: `POST /dispatch/interpret` accepts `{org_id, instruction}` and returns `{status: "not_implemented", intended_response_shape: {...}}` — documents the contract a future Dify/FastMCP integration would fulfill (action/confidence/delivery_id/driver_id/clarification_needed) without calling any AI or interpreting the instruction.
12. **Webhook error-reporting robustness (Day 13-14, found during evaluation)**: `telegram_webhook`'s own "something went wrong" reply used the same unguarded `send_message` as everything else, so a Telegram-side failure to deliver *that* notification (blocked bot, deleted chat, rate limit) crashed the whole request with a 500 instead of leaving an already-handled application error alone. Fixed with a `_notify()` wrapper that catches and logs `send_message` failures instead of propagating them.

## 4. Data model shape (implemented Day 1-2, multi-org-aware)

Implemented in `nbs/01_models.ipynb` → `fastlink/models.py`, as plain dataclasses created via `fastsql`'s `db.create()`, with PostGIS geometry columns, foreign keys, and constraints layered on afterwards (fastsql's dataclass API can't express those directly — see `init_db()`):

- `organisation` — id, name, contact info, created_at
- `driver` — id, phone_number, telegram_id (nullable until first accept), name, created_at
- `org_driver_membership` — org_id, driver_id, status (invited / active / revoked), invited_at, accepted_at, revoked_at, revoked_by — **this join table is where multi-org-awareness lives**; a driver has one row per org relationship
- `invite` — id, org_id, driver_phone, token, expires_at, consumed_at
- `delivery` — id, org_id, driver_id (nullable until assigned), customer_phone, pickup_point (geometry), dropoff_point (geometry), status, created_at
- `delivery_event` — id, delivery_id, status, location (geometry, nullable), created_at — append-only log for tracking + audit trail
- `driver_location` — driver_id, org_id, point (geometry), recorded_at — latest-position row per (driver, org), not a time series

Key modeling point: **revocation is per org-driver relationship, not per driver.** A driver revoked by Org A stays active with Org B. This is baked into the membership table's status field from the start.

Not yet modeled, needed for section 6b: a way to authorize the customer tracking page without a login — most likely a signed token derived from `delivery.id` (+ `INVITE_TOKEN_SECRET` or a dedicated secret), verified on request rather than stored as its own table row. Decide during Day 6-8 when the tracking page is built.

## 5. Day-by-day sequence (2 weeks / 14 days)

**Days 1–2 — Foundations: DONE.** See `PROGRESS.md` for what actually landed.

**Days 3–5 — Onboarding handshake (the thesis's core research contribution)**
- Org dashboard: create org, add driver by phone number → generates invite + SMS
- Telegram `/start <token>` flow: decode token, create/link driver record, mark membership active
- Revocation: org dashboard action → membership status flips → bot enforces it on next driver action
- Test end-to-end: org invites a real phone → SMS arrives → tap → Telegram → accept → shows active in dashboard

**Days 6–8 — Delivery core loop**
- Org dashboard: create delivery job (pickup/dropoff, customer phone), assign to an active driver
- Driver-side: job notification via chat message with a Mini App button; driver opens the Mini App to accept/reject and update status (picked up / en route / delivered) — see section 6a
- Customer-side: SMS on key status changes (assigned, en route, delivered), each carrying a signed tracking link — see section 6b
- `delivery_event` log populated on every status change

**Days 9–10 — Location + map**
- Driver location capture via Telegram (live location sharing, or captured from within the Mini App via the browser geolocation API) written to PostGIS
- `MapLibreMap(id, center, zoom, markers=[], route=None)` reusable FastHTML component, own module (`fastlink.components.map`) — used in the org dashboard, the driver Mini App, and the customer tracking page
- Wire into dashboard and tracking page; basic Geoapify route line

**Days 11–12 — Hardening + AI dispatcher stub**
- Error handling on the invite/revoke paths (expired tokens, double-accepts, revoked-driver-tries-to-act) and on expired/invalid tracking links
- Define and stub the AI dispatcher interface (e.g., a `POST /dispatch/interpret` endpoint that would eventually call Dify/FastMCP) — implement just enough to demonstrate the intended contract, per thesis scope
- Basic auth/access control on the org dashboard, `initData` HMAC verification on every Mini App route, signed-token verification on every tracking-page route

**Days 13–14 — Evaluation + writeup support: DONE.** See `EVALUATION.md` for the full RQ1-3 writeup (design summary, test matrix, and captured evidence per research question) and `PROGRESS.md` for what actually landed, including a real bug found and fixed during this pass (webhook crash on a failed Telegram notification).

## 6. MapLibre-in-FastHTML: yes, and it's reusable

Worth building as a reusable component from the start, since it's used in at least three places (org dashboard live driver tracking, the driver Mini App, the customer tracking page) and again later for any startup dashboard work.

Approach: FastHTML renders a `<div id="map-...">` placeholder plus a `<script>` block (FastHTML supports inline/attached JS) that initializes MapLibre GL JS against that div. Wrapped in a small Python helper — `MapLibreMap(id, center, zoom, markers=[], route=None, live_url=None)` — that returns the FastHTML component (div + script tag). **Implemented as `fastlink.maplibre`**, not `fastlink.components.map` as originally sketched — flat naming, matching every other module in the project, rather than introducing a subpackage for one component. Live updates use polling, as anticipated: the dashboard and tracking pages poll a small `{lat,lng}`-only JSON endpoint every 5s and move the driver marker via `Marker.setLngLat()`.

One wrinkle the original sketch didn't anticipate: the driver Mini App page can't be a server-rendered FastHTML component tree like the dashboard/tracking pages, because `Telegram.WebApp.initData` only exists client-side — the page has to be a shell that fetches its data (and the map's markers/route) via authenticated `fetch()` after load. That means the Mini App's map-init JS is a separate hand-written copy of the same logic, not a call into `MapLibreMap`/`maplibre_script()` directly, though it does share the server-side pieces that don't depend on live delivery data (`MAPLIBRE_HEAD`, `map_style_url()`). Any future change to the map JS needs to be applied in both `fastlink/maplibre.py` and the Mini App template in `app.py` until that's refactored.

Built this component on Day 9 as a standalone module (`fastlink.maplibre`) before wiring it into the dashboard, the Mini App, or the tracking page, as planned.

## 6a. Driver interface: Telegram Mini App (WebApp), not chat-only

Decided Day 1: instead of (or alongside) inline accept/reject buttons in chat, the driver's actual working UI — their active jobs, which org each job is from, live map, accept/reject, status updates — is a **Telegram Mini App**, i.e. a FastHTML-rendered page opened inside Telegram's in-app browser.

How it works:
- Register a Web App URL with BotFather for the bot.
- When a job is sent to a driver, the chat message carries a button with `web_app={"url": "https://<PUBLIC_BASE_URL>/driver/delivery/<id>"}` instead of (or alongside) plain inline-keyboard callback buttons.
- Tapping it opens that URL inside Telegram, styled to match Telegram's theme — Telegram injects a `Telegram.WebApp` JS object client-side (theme colors, safe-area insets, etc).
- The FastHTML route at that URL renders the delivery detail page: pickup/dropoff on a MapLibre map (reusing the `MapLibreMap` component from section 6), accept/reject controls, live status.
- **Implemented (Day 6-8) as direct authenticated `fetch()` calls, not `sendData`/`web_app_data`.** The shell page's JS calls `/driver/delivery/{id}/data` and `/driver/delivery/{id}/status` directly, sending `Telegram.WebApp.initData` as an `X-Telegram-Init-Data` header on each request, verified server-side every time. `sendData()`+`close()` is the right tool for a single-decision picker that closes itself after one choice; this Mini App is an always-open, multi-job home view (`/driver` lists every one of a driver's open jobs across orgs) where a delivery moves through several sequential states without the app ever closing, so a request/response API fits better than a one-shot postback.
- **Auth, two separate layers — do not conflate them:**
  1. **App access** (identity-level): every Mini App page verifies `Telegram.WebApp.initData` server-side — an HMAC check using the bot token, confirming the request genuinely came from that driver's authenticated Telegram session. Once a driver has completed `/start` once (for *any* org), they have indefinite access to the Mini App itself. This is the only auth mechanism for `/driver/*` routes; do not add a separate login flow.
  2. **Per-org data visibility** (membership-level): what the driver *sees inside* the app — which orgs' jobs appear — is filtered live by `org_driver_membership.status == 'active'` for that driver. When an org revokes, that org's jobs/data disappear from the driver's view on next load. **Revocation never revokes app access itself** — a driver revoked by Org A keeps using the Mini App normally for Org B (and could be re-invited by Org A later). Get this wrong and a single-org revocation looks like an account ban, which breaks the multi-org model the data layer already supports.
- No separate framework (e.g. python-telegram-bot) introduced for this — kept as plain `httpx` calls in `fastlink/telegram.py` and manual branching on update type in the `/telegram/webhook` handler, consistent with the rest of the stack's "no more machinery than needed" approach.

A driver's Mini App home view should show: which orgs they're currently active with, their assigned jobs across orgs (multi-org-aware per the data model, even though the *demo* only runs one org), and a map. This is still single-organisation in practice for the 2-week demo, per section 1's scope boundary — the multi-org view is just "don't hardcode assumptions that break when org #2 exists," not a feature to build UI polish for.

## 6b. Customer interface: plain browser tracking page via SMS link, not Telegram

Decided Day 1: customers cannot be assumed to use Telegram at all, so their tracking experience must not depend on it. Instead, every customer-facing status SMS (assigned / en route / delivered) includes a plain `https://` link to a FastHTML-rendered tracking page — `/track/<delivery_id>?token=<signed_token>` — that opens in whatever default browser the customer's phone has, no app or account required.

- The link's token is a short signed value (not a session, not a login) proving the holder was legitimately sent this link — verified server-side on each request, same HMAC-signing approach as the driver invite token, just a separate secret/purpose so a leaked tracking link can't be replayed as an invite token or vice versa.
- The token is **disposable, not permanent**: it's valid only while its delivery is active, and is invalidated once that delivery reaches a terminal status (`delivered`, or a future `cancelled`). A tracking link from a past, completed delivery should not keep working indefinitely.
- The page is read-only: current delivery status, a MapLibre map (reusing the `MapLibreMap` component) showing the live driver position once assigned, and the pickup/dropoff points. No accept/reject controls — that's the driver Mini App's job.
- Because this is a normal browser page, not a Telegram WebApp, there's no `initData` to verify — the signed, disposable token in the query string is the entire auth story for this route.
- Still open for Day 6-8: exact expiry mechanics (checked against `delivery.status` at request time vs. an embedded expiry claim) and whether every status SMS reuses one token per delivery or each gets its own.

## 7. How to brief Claude Code day-to-day

Point it at this file plus the repo. Ask it to keep `PROGRESS.md` up to date with where the 14-day sequence actually is versus planned, since slippage on Days 3–5 (the hardest part — the SMS/Telegram handshake) will cascade. If something in section 1's scope boundary gets tempting to expand, that's the moment to stop and re-check against this doc rather than the thesis PDF directly.
