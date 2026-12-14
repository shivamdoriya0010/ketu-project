# KOTU ReturnDesk

A small returns system for KOTU's online uniform store. Parents request a return of a delivered order; KOTU staff approve it,
compare courier rates and issue the refund through Razorpay.

* **Backend:** Python 3.12 · FastAPI · PostgreSQL 16 (plain SQL via psycopg 3) — implements `docs/API_CONTRACT.md`
* **Parent portal:** React 18 + Vite, mobile-first (designed at 360 px), served by nginx which also proxies `/api`
* **Everything in Docker Compose:** db, API, web and the kit's mock courier/Razorpay server

## 1. Run it (one command)

Requirements: Docker with Compose v2. Nothing else.

```bash
git clone <repo-url> returndesk && cd returndesk
docker compose up --build
```

First build takes a few minutes (npm + pip). When the logs settle:

| What | URL |
|---|---|
| Parent portal | http://localhost:3000 |
| API (health) | http://localhost:8000/api/health |
| API docs (Swagger, auto-generated) | http://localhost:8000/api/docs |
| Mock iThink / ShipDelight / Razorpay | http://localhost:9100 |

Migrations and seed data run automatically when the API starts (guarded by a Postgres advisory lock, so they are safe to run
from several containers at once). No `.env` file is needed — every variable has a default in `docker-compose.yml`. To change
anything, `cp .env.example .env` and edit.

### Try the parent portal
1. Open http://localhost:3000 and enter the demo phone **9000000001**.
2. OTP is **123456** (because `APP_ENV=test`, no SMS is sent). With `APP_ENV=production`/`development` OTPs are random
   and printed in the API log (`docker compose logs api`) because no SMS provider is wired up.
3. My orders → **Request a return** → choose items and a reason → **Review refund** (GST breakdown) → **Confirm** → track status.
   Demo orders cover: shipped to Haryana (CGST/SGST), to Delhi (IGST), a belt (18 %), a >₹2,500 blazer (18 %), an order outside
   the 15-day window and one not yet delivered.

### Seeded staff users (hashed with scrypt)
| Email | Password | Role |
|---|---|---|
| support@kotu.test | Support@123 | SUPPORT |
| warehouse@kotu.test | Warehouse@123 | WAREHOUSE |
| admin@kotu.test | Admin@123 | ADMIN |

Staff features are API-only (the assignment scoped the web app to the parent portal). Use Swagger at `/api/docs`
(Authorize with the token from `POST /api/auth/staff/login`), or curl:

```bash
TOKEN=$(curl -s localhost:8000/api/auth/staff/login -d '{"email":"support@kotu.test","password":"Support@123"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')
curl -s -H "Authorization: Bearer $TOKEN" "localhost:8000/api/staff/tickets?status=LODGED"
```

## 2. Run the tests

**GST unit tests** (pure Python, no database needed):
```bash
cd backend && pip install -r requirements.txt && python -m pytest tests -q
```

**Acceptance tests** (the kit's 5 public tests + 33 extra tests of mine; need the stack running with `APP_ENV=test`, the default):
```bash
docker compose up --build -d
cd public_tests && pip install -r requirements.txt
CANDIDATE_URL=http://localhost:8000 MOCK_URL=http://localhost:9100 pytest -q
```

## 3. Develop without Docker
```bash
docker compose up -d db mock                    # just Postgres (+mocks)… or run your own
cd backend && pip install -r requirements.txt
export DATABASE_URL=postgresql://returndesk:change-me-in-real-deployments@localhost:5432/returndesk   # db port is not published by default; add `ports: ["5432:5432"]` to the db service
export APP_ENV=test SHOPIFY_WEBHOOK_SECRET=kotu_test_secret
uvicorn app.main:app --reload --port 8000
cd ../frontend && npm install && npm run dev    # http://localhost:3000, proxies /api to :8000
```

## 4. Project layout
```
backend/app/gst.py               money parsing, eligibility, GST refund maths (pure, unit-tested)
backend/app/webhook.py           Shopify payload validation + idempotent upsert
backend/app/auth_service.py      OTP + staff login
backend/app/tickets_service.py   lodge / read / list / transition / refund
backend/app/couriers.py          parallel courier quotes with timeouts
backend/app/main.py              routes (thin)
backend/migrations/              SQL migrations (applied in order at start-up)
backend/tests/test_gst.py        unit tests
frontend/src/                    portal (screens/, components/, api.js)
mocks/                           the kit's mock server (Dockerised)
public_tests/                    kit smoke tests + test_extra.py (mine)
docs/                            API contract, write-up
```

## 5. How the important guarantees are met

| Requirement | Mechanism |
|---|---|
| Webhook authenticity | HMAC-SHA256 over the **raw bytes**, base64, `hmac.compare_digest`. Checked before parsing anything. |
| Webhook retries | `webhook_events.webhook_id` primary key; `INSERT … ON CONFLICT DO NOTHING` inside the same transaction as the upsert. Concurrent duplicates: exactly one wins. |
| Money | Integer paise only. Shopify strings are parsed with a strict regex (≤ 2 decimals) → `Decimal` → int. Rounding half-up is done with integer arithmetic `(2n + d) // 2d`. The ₹2,500 test compares `line_paid > 250000 × qty` exactly (no division). |
| No over-returning | Lodging locks the order row (`SELECT … FOR UPDATE`) so returnable quantity is checked and consumed atomically. |
| Idempotent lodging | `Idempotency-Key` stored per customer; same key + same body → same ticket; same key + different body → `422`. |
| State machine race | Compare-and-set `UPDATE … WHERE id = ? AND status = ?`; the loser matches 0 rows → `409`. |
| Refund exactly once | Ticket row locked `FOR UPDATE` for the whole operation (incl. the Razorpay call). A second admin waits, then sees `CLOSED` → `409`. Same key → stored response replayed, no 2nd call. Razorpay failure → rollback, ticket stays `TO_BE_REFUNDED`, `502`. A stable `X-Refund-Idempotency` header is also sent so the real gateway can dedupe. |
| Courier timeouts | `asyncio.gather` of both calls, each capped by `asyncio.timeout(2)` (a wall-clock cap, not only a read timeout). One slow courier → partial result in ≈2 s. |
| SQL safety | Parameterised SQL only; `q` search uses `position()` so `%`, `_`, `'` are literal. |
| Auth | HS256 JWT (algorithm pinned, `exp` required). Staff role is re-read from the DB on every request. Customers are scoped by normalised phone; someone else's order/ticket is `404`, never `403`. |
| OTP | Random 6-digit, stored as HMAC, 5-minute expiry, single use, 5 attempts, 30 s resend cooldown (outside `APP_ENV=test`). |

## 6. Decisions (where the contract is silent)

* **Stack:** FastAPI + raw SQL rather than an ORM — the correctness-critical parts are locks and compare-and-set updates that are clearest as SQL.
* **Error shape for generic problems:** unknown routes → `404 NOT_FOUND`, wrong method → `405 METHOD_NOT_ALLOWED`, unexpected → `500 INTERNAL_ERROR`, all in the contract's `{"error": {code, message}}` envelope. Unparseable JSON on any endpoint → `400 INVALID_PAYLOAD`; valid JSON but not an object → `422`.
* **Check order:** 401 (auth) → 403 (role) → 400 (idempotency key) → body validation → 404 → business rules. For transitions: unknown `to` 422 → ticket 404 → illegal transition 409 → wrong role 403 → missing note 422. So an *illegal* transition is `409` even for the wrong role; a *legal* one by the wrong role is `403`.
* **15-day window:** inclusive — exactly 15 × 24 h is still returnable; one second more is `OUTSIDE_RETURN_WINDOW`. Reason priority in my-orders follows the contract table: `NOT_DELIVERED` > `OUTSIDE_RETURN_WINDOW` > `FULLY_RETURNED`.
* **Case/format tolerance:** `product_type` and `province_code` are compared case-insensitively (`belt`, `hr`). Missing `shipping_address` → treated as non-Haryana (IGST).
* **Line order:** `lines`/`items` keep the order Shopify/the customer sent.
* **Webhook strictness:** money with more than 2 decimals, float money, discount larger than the line value, duplicate line ids, bad phone, missing `X-Shopify-Webhook-Id` → `400 INVALID_PAYLOAD`. A re-delivered (new id) order whose lines changed updates the order; lines already referenced by a ticket are never deleted, and a ticket's refund amount is a **snapshot** taken at lodging time.
* **Idempotency scope:** tickets: per customer + key. Refunds: per ticket + key (so a reused constant key on another ticket is a fresh request). A refund that fails with `502` does **not** store the key, so the same key can retry.
* **Rejection note** is visible to the parent in the tracker (it is the reason); other staff notes are not.
* **Zero-value lines** (100 % discount) lodge with ₹0 refund; the Razorpay mock rejects ₹0, so staff would get `502` — a real system should close those without a gateway call (listed under gaps).
* **Extra endpoints (not in the contract, used by the portal):** `GET /api/me/tickets`, `POST /api/me/refund-preview` (same validation and GST code as lodging, saves nothing — keeps the GST logic in one place instead of duplicating it in JavaScript). Extra fields on orders/tickets (`order_name`, `history`, `unit_price_paise`, …) are additive.
* **JWT secret** is random per process if `JWT_SECRET` is unset (fine for dev; set it in real deployments so restarts and multiple replicas agree).
* **APP_ENV defaults to `test` in docker-compose** so the kit's tests and the demo login work out of the box. **Set `APP_ENV=production` for any real deployment.**

## 7. Edge cases handled (details in the write-up)
Tampered/missing HMAC, HMAC over re-serialised JSON, replayed and concurrent webhook ids, order updates, 7+ phone formats, NUL bytes
and oversized integers (would be 500s in Postgres), non-integer/bool quantities, duplicate line ids, cross-customer access,
`alg=none` token forgery, concurrent lodging, concurrent transitions, double refunds, courier hang / 500 / malformed reply,
Razorpay failure then retry, `%`/`_`/`'` in search, page-size cap.

## 8. Known gaps
See `docs/ReturnDesk-Writeup.pdf` / `.docx`. Short version: no staff web UI; no SMS provider; a crash between the Razorpay response and the DB
commit could leave money refunded with the ticket still `TO_BE_REFUNDED` (mitigated by the idempotency header, would be solved
properly with an outbox/reconciliation job); no rate limiting on login; no exchange flow; single API replica tested.

## 9. AI tools used
Claude (Anthropic) was used as a coding assistant for scaffolding and test-writing; all code was reviewed, run and tested by me.
