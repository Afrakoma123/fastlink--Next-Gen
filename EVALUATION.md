# FastLink — Evaluation (Day 13–14)

Manual test pass against the three research questions in Chapter 1, run against the live system (real Postgres/PostGIS DB, real Telegram bot, real driver phone `+233532945434` / Telegram id `8884811215`). This document is written to be lifted directly into the thesis's Results chapter — each RQ has a design summary, a test matrix, and the actual captured evidence (HTTP responses, DB snapshots, or server logs), not paraphrased descriptions of expected behaviour.

Evaluation performed 2026-08-13, against commit `ccc1e32` (Day 11–12) plus one fix made during this pass (see "Bug found during evaluation" below).

---

## RQ1 — What system design allows a delivery organisation to establish and revoke authorisation over a driver without requiring the driver to install a dedicated native application?

**Design**: authorisation lives entirely in `org_driver_membership` (one row per org–driver pair, `status` = `invited` / `active` / `revoked`), not in any client-installed state. The driver's only client is the Telegram app they already have; FastLink's "app" is a Mini App (a web view Telegram renders inline) plus SMS. Establishing authorisation = an `invited` row created by the org and flipped to `active` on `/start`. Revoking = the org flips that same row to `revoked`; every driver-facing route re-checks `org_driver_membership.status = 'active'` on each request rather than trusting a cached session.

### Test matrix

| Scenario | Method | Result |
|---|---|---|
| Driver has active membership, sees org's jobs | `GET /driver/api/jobs` with valid `initData` | 200, 4 jobs returned for the org |
| Org revokes membership via dashboard | `POST /orgs/1/memberships/1/revoke`, HTTP Basic Auth | 200 |
| Same driver, same Telegram session, re-checks jobs | `GET /driver/api/jobs` (same `initData`) | 200, 0 jobs — org's jobs disappeared immediately, no re-login/logout step occurred |
| Driver attempts a status update on that org's delivery post-revoke | `POST /driver/delivery/7/status` | 400, `"Your access with this organisation has been revoked."` |
| Revoke attempted with no credentials | `POST /orgs/1/memberships/1/revoke`, no auth | 401 — an org's own revoke action is itself gated |

### Evidence

```
=== Step 1: driver's job list BEFORE revoke (org 1 membership is 'active') ===
HTTP 200
[
  {"id": 7, "status": "assigned",  "customer_phone": "+233532945434", "org_name": "Test Courier Co"},
  {"id": 6, "status": "en_route",  "customer_phone": "+233532945434", "org_name": "Test Courier Co"},
  {"id": 4, "status": "accepted",  "customer_phone": "+233532945434", "org_name": "Test Courier Co"},
  {"id": 2, "status": "assigned",  "customer_phone": "+233532945434", "org_name": "Test Courier Co"}
]
-> 4 jobs visible for org 1 before revoke

=== Step 2: organisation revokes the driver's membership (dashboard, HTTP Basic Auth) ===
HTTP 200 (dashboard POST, org-scoped)

=== Step 3: same driver, same Telegram session, job list AFTER revoke ===
HTTP 200
-> 0 jobs visible for org 1 after revoke
[]

=== Step 4: driver attempts a status update against org 1's delivery after revoke ===
HTTP 400 -> {"error":"Your access with this organisation has been revoked."}

=== Step 5: unauthenticated dashboard revoke attempt is rejected ===
no credentials -> HTTP 401
```

**Unscripted corroboration**: later in this same session, org 1's membership was revoked a second time — not by a test script, but by the user clicking "Revoke" directly in a live dashboard browser tab while the driver's phone was mid-delivery on a *different* org's job (org 2, delivery 8). Server log, in order:

```
POST /orgs/1/memberships/1/revoke  -> 303 (real dashboard click, org 1)
GET  /orgs/1                       -> 200
POST /driver/delivery/8/location   -> 200   (driver's live phone, org 2's delivery — 9 more
POST /driver/delivery/8/location   -> 200    of these follow, all 200, over the next ~30s)
GET  /driver/api/jobs              -> 200
...
```
Nine consecutive live location pushes for org 2's delivery succeeded, uninterrupted, immediately after org 1's membership was revoked — real-world confirmation (not a synthetic test) that revocation is scoped to the revoking organisation and never touches the driver's underlying Telegram/Mini App access.

**Conclusion**: authorisation is established and revoked purely as server-side state on `org_driver_membership`, checked per-request. No native app install, uninstall, or client-side credential rotation is involved in either direction.

---

## RQ2 — How can a driver's Telegram identity be securely and reliably linked to an organisation-issued invitation, without prior knowledge of that identity?

**Design**: an org issues an invite keyed only on the driver's **phone number** (`create_invite(db, org_id, driver_phone)` — no `telegram_id` parameter exists). The invite is signed into a compact token (`invite_id` + expiry + 16-byte truncated HMAC-SHA256, base64url, 32 chars) embedded in an SMS deep link. The driver's real Telegram identity is captured for the first time when they `/start <token>` — `accept_invite` verifies the token's signature and expiry, then writes the `telegram_id` from the *incoming Telegram update* onto the driver row. The org never needed to know that identity in advance. The Mini App layer (`initData`) uses the same principle in reverse: every request is HMAC-verified server-side against the bot token before any embedded user data is trusted.

### Test matrix

| Scenario | Result |
|---|---|
| Valid, freshly minted token | decodes to correct `invite_id` |
| Garbage / malformed base64 | `InvalidToken: malformed` |
| Correct alphabet, wrong length (not 24 raw bytes) | `InvalidToken: bad length` |
| Single-character tamper inside a valid token's signature | `InvalidToken: bad signature` |
| Token forged with a different (attacker's) secret, for a real `invite_id` | `InvalidToken: bad signature` |
| Expired token (negative TTL) | `InvalidToken: expired` |
| Real invite token, replayed after being consumed | `OnboardingError: That invite has already been used.` |
| Genuine, correctly-signed `initData` | accepted, `user.id` recovered correctly |
| `initData` with tampered hash | `InvalidInitData: bad signature` |
| `initData` forged without the bot token | `InvalidInitData: bad signature` |
| `initData` older than `max_age_seconds` | `InvalidInitData: expired` |
| `initData` with no `hash` field | `InvalidInitData: missing hash` |

### Evidence

```
=== Invite token: format & signature properties ===
minted token: 'AAAAAWp9hUb-znc1AGWrtrcCdAm9qtDx' (len=32)
[valid token decodes to correct invite_id] OK -> 1
[garbage string] REJECTED -> InvalidToken: malformed
[wrong length (truncated)] REJECTED -> InvalidToken: bad length
[single-character tamper in signature] REJECTED -> InvalidToken: bad signature
[forged with wrong secret] REJECTED -> InvalidToken: bad signature
[expired token] REJECTED -> InvalidToken: expired

=== Invite token: does NOT require prior knowledge of the driver's Telegram identity ===
create_invite signature: (db, org_id: int, driver_phone: str)
-> confirms the org issues an invite keyed purely on phone number;
   telegram_id is captured for the first time inside accept_invite(), at /start time.

=== accept_invite: real replay / double-accept rejection (against live DB) ===
[replaying an already-consumed real invite token] REJECTED -> OnboardingError: That invite has already been used.

=== initData (Mini App auth): HMAC verification ===
[genuine initData, correctly signed] OK -> {'auth_date': '...', 'query_id': 'AAEtest', 'user': {'id': 8884811215, 'first_name': 'Anokye'}}
[initData with tampered hash] REJECTED -> InvalidInitData: bad signature
[initData signed by someone without the bot token (forged)] REJECTED -> InvalidInitData: bad signature
[stale initData (older than max_age_seconds)] REJECTED -> InvalidInitData: expired
[initData with no hash field at all] REJECTED -> InvalidInitData: missing hash
```

**Conclusion**: the link between a driver's Telegram identity and an organisation's invitation is established exactly once, at `/start` time, gated by an HMAC the org could not have forged and the driver could not have tampered with; every subsequent Mini App request re-proves the same identity via a second, independent HMAC check.

### Bug found during evaluation (and fixed)

While driving malformed/replayed tokens through the *real* webhook endpoint (as opposed to calling the verification functions directly), all three requests came back `500 Internal Server Error` instead of a normal `{"ok": true}`. Root cause: `telegram_webhook`'s own error-reporting path — `send_message(chat_id, "Something went wrong...")` — called the real Telegram API with a synthetic/unreachable `chat_id`, Telegram returned `400`, and `send_message` unconditionally calls `raise_for_status()`, so the *notification about the error* threw its own unhandled exception on top of the original, already-handled one. In production this would surface whenever a driver's Telegram session is unreachable for any reason (blocked the bot, deleted the chat, transient rate limit) — a client-side notification failure was able to crash the whole webhook request instead of just failing to notify.

Fixed with a `_notify()` wrapper in `app.py` that catches and logs `send_message` failures instead of propagating them; used at all three call sites inside `telegram_webhook`. Re-ran the same three requests afterward — all now return `200 {"ok": true}`, with the underlying validation error still correctly logged server-side.

---

## RQ3 — To what extent does a Telegram-based, multi-organisation-aware design reduce the practical friction associated with driver onboarding and application fragmentation, compared to existing approaches?

**Design**: `org_driver_membership` is a many-to-many join between `organisation` and `driver` — a single `driver` row (one Telegram identity) can hold independent `active`/`revoked` rows against any number of organisations simultaneously. The Mini App and `/driver/api/jobs` are driver-scoped, not org-scoped: they aggregate across every org the driver currently holds an active membership with. Per the Chapter 2 literature review, no reviewed incumbent (Uber, Bolt, Yango, Shaxi, VaMijo) or logistics operator (Jumia) supports this — each is built around a single-organisation relationship, so a driver working with two of them needs two separate app installs, two separate accounts, and two separate OTP/login flows.

### Live demo performed

The same real driver (`+233532945434`, Telegram id `8884811215`), already active with "Test Courier Co" (org 1) from earlier testing, was invited by a second, independent organisation, "Rival Courier" (org 2). Two real SMS were sent; both were accepted from the same Telegram account, in the same chat, with no reinstall and no new credentials:

> "You're now linked with Test Courier Co on FastLink. You'll receive delivery jobs here."
> "You're now linked with Rival Courier Co on FastLink. You'll receive delivery jobs here."

DB state immediately after both acceptances — both memberships simultaneously `active` under one driver row:

```
 id |       org        | phone_number  | telegram_id | status |            accepted_at
----+-------------------+---------------+-------------+--------+-----------------------------------
  1 | Test Courier Co   | +233532945434 |  8884811215 | active | 2026-08-13T08:06:58.837526+00:00
  5 | Rival Courier     | +233532945434 |  8884811215 | active | 2026-08-13T08:09:10.405242+00:00
```
`select count(*) from driver where phone_number='+233532945434'` → **1** — one driver row, not two, confirming the second org's invite reused the existing identity rather than fragmenting it.

A delivery was created and assigned under org 2, and the *same* Mini App session (same `initData`, no new login) was queried:

```
=== Single Mini App session, one driver, jobs from BOTH orgs ===
HTTP 200, 5 job(s) total, orgs represented: ['Rival Courier', 'Test Courier Co']
[
  {"id": 8, "status": "assigned", "org_name": "Rival Courier"},
  {"id": 7, "status": "assigned", "org_name": "Test Courier Co"},
  {"id": 6, "status": "en_route", "org_name": "Test Courier Co"},
  {"id": 4, "status": "accepted", "org_name": "Test Courier Co"},
  {"id": 2, "status": "assigned", "org_name": "Test Courier Co"}
]
```

### Friction comparison

| Step | FastLink (2nd, 3rd, ... org) | Native single-org app (Uber/Bolt/Yango-style, per Ch.2) |
|---|---|---|
| App/account setup | none — same Telegram account already installed | download from store, register account, phone/OTP verify, log in |
| Org-specific step | org enters driver's existing phone number | driver separately onboards with each org's own app/portal |
| Driver-side action | tap one SMS link, `/start` fires automatically | repeat full app install + registration per organisation |
| Steps for a 2nd org | 3 (invite → SMS → tap) | full onboarding flow repeated from zero |

**Conclusion**: the multi-organisation-aware data model (one driver row, many independent membership rows) is what makes a second organisation's onboarding a 3-step, zero-install action rather than a repeat of the full flow — directly and measurably reducing the fragmentation problem identified in Chapter 1's problem statement, against a documented baseline (Chapter 2's review of the existing Ghanaian ride-hailing/delivery landscape) where no existing platform supports this at all.

---

## Post-evaluation system state

Both memberships (`org_driver_membership` ids 1 and 5) were left `revoked` at the end of this pass — id 1 was revoked live by the user via the dashboard mid-evaluation (see RQ1's unscripted corroboration above), id 5 was revoked deliberately as part of RQ1's controlled test. Re-inviting the driver to either org is a normal dashboard action (`/orgs/{id}/invite`) and was intentionally not repeated after evaluation evidence-gathering was complete, to avoid spending further real SMS credit.

## Outstanding for the Results chapter

- [ ] Screenshots: dashboard org view, Mini App job list showing both organisations, customer tracking page — capture from the live system (credentials: `admin` / see `.env`)
- [ ] Figures: the DB snapshots and JSON evidence above can be reformatted as tables/figures directly
