import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import auth_service, couriers, db, orders_service, seed, tickets_service as ts, webhook
from .config import settings
from .deps import (Principal, admin_only, customer_only, idempotency_key, json_object, parse_id, staff_any)
from .errors import ApiError, install_handlers
from .phone import normalize_phone
from .security import verify_shopify_hmac

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    await run_in_threadpool(db.run_migrations)
    db.init_pool()
    await run_in_threadpool(seed.run_seed)
    yield
    db.pool.close()


app = FastAPI(title="KOTU ReturnDesk API", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)
install_handlers(app)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"],
                   allow_headers=["Authorization", "Content-Type", "Idempotency-Key"])


@app.get("/api/health")
def health():
    return {"status": "ok"}


# ------------------------------------------------------------------ webhook
@app.post("/api/webhooks/shopify/orders")
async def shopify_orders(request: Request):
    raw = await request.body()  # raw bytes: the signature is over exactly what Shopify sent
    if not verify_shopify_hmac(raw, request.headers.get("x-shopify-hmac-sha256")):
        raise ApiError(401, "INVALID_SIGNATURE", "Missing or invalid webhook signature")
    webhook_id = (request.headers.get("x-shopify-webhook-id") or "").strip()
    if not webhook_id or len(webhook_id) > 200:
        raise ApiError(400, "INVALID_PAYLOAD", "X-Shopify-Webhook-Id header is required")
    order = webhook.parse_order(raw)
    order_id, duplicate = await run_in_threadpool(webhook.ingest, webhook_id, order)
    return {"order_id": order_id, "duplicate": duplicate}


# ------------------------------------------------------------------ auth
def _phone_or_422(body: dict) -> str:
    phone = normalize_phone(body.get("phone"))
    if phone is None:
        raise ApiError(422, "INVALID_PHONE", "Enter a valid 10-digit Indian mobile number")
    return phone


@app.post("/api/auth/otp/request")
async def otp_request(request: Request):
    body = await json_object(request)
    phone = _phone_or_422(body)
    await run_in_threadpool(auth_service.request_otp, phone)
    return {"sent": True}


@app.post("/api/auth/otp/verify")
async def otp_verify(request: Request):
    body = await json_object(request)
    phone = _phone_or_422(body)
    otp = body.get("otp")
    if not isinstance(otp, str) or not otp.strip():
        raise ApiError(422, "VALIDATION_ERROR", "otp is required")
    token = await run_in_threadpool(auth_service.verify_otp, phone, otp.strip())
    return {"token": token}


@app.post("/api/auth/staff/login")
async def staff_login(request: Request):
    body = await json_object(request)
    email, password = body.get("email"), body.get("password")
    if not isinstance(email, str) or not email.strip() or not isinstance(password, str) or not password or len(password) > 200 or len(email) > 320:
        raise ApiError(422, "VALIDATION_ERROR", "email and password are required")
    token, role = await run_in_threadpool(auth_service.staff_login, email, password)
    return {"token": token, "role": role}


# ------------------------------------------------------------------ customer
@app.get("/api/me/orders")
def me_orders(p: Principal = Depends(customer_only)):
    return {"orders": orders_service.my_orders(p.phone)}


@app.get("/api/me/tickets")
def me_tickets(p: Principal = Depends(customer_only)):
    """(extra) the customer's own return requests, newest first."""
    with db.tx() as conn:
        return {"tickets": ts.load_tickets(conn, "o.phone = %s", (p.phone,), with_events=True)}


@app.post("/api/me/refund-preview")
async def refund_preview(request: Request, p: Principal = Depends(customer_only)):
    """(extra) same validation and GST maths as lodging, but nothing is saved."""
    clean = ts.validate_ticket_body(await json_object(request))
    refund = await run_in_threadpool(ts.preview_refund, clean, p)
    return {"refund": refund}


@app.post("/api/tickets")
async def create_ticket(request: Request, p: Principal = Depends(customer_only)):
    key = idempotency_key(request)
    clean = ts.validate_ticket_body(await json_object(request))
    status, ticket = await run_in_threadpool(ts.lodge_ticket, clean, key, p)
    return JSONResponse(status_code=status, content=ticket, headers={"Idempotent-Replayed": "true"} if status == 200 else {})


@app.get("/api/tickets/{ticket_id}")
def read_ticket(ticket_id: str, request: Request):
    from .deps import authenticate
    p = authenticate(request)
    tid = parse_id(ticket_id)
    if tid is None:
        raise ApiError(404, "TICKET_NOT_FOUND", "Ticket not found")
    return ts.get_ticket(tid, p)


# ------------------------------------------------------------------ staff
@app.get("/api/staff/tickets")
def staff_tickets(request: Request, _: Principal = Depends(staff_any)):
    qp = request.query_params
    status = qp.get("status") or None
    if status is not None and status not in ts.STATUSES:
        raise ApiError(422, "VALIDATION_ERROR", f"status must be one of {', '.join(ts.STATUSES)}")
    q = qp.get("q") or None
    if q is not None and "\x00" in q:
        raise ApiError(422, "VALIDATION_ERROR", "invalid q")
    try:
        page = int(qp.get("page", "1"))
        page_size = int(qp.get("page_size", "20"))
    except ValueError:
        raise ApiError(422, "VALIDATION_ERROR", "page and page_size must be integers")
    if page < 1 or page_size < 1 or page > 1_000_000:
        raise ApiError(422, "VALIDATION_ERROR", "page and page_size must be >= 1")
    return ts.list_staff_tickets(status, q, page, min(page_size, 100))


@app.post("/api/staff/tickets/{ticket_id}/transition")
async def transition(ticket_id: str, request: Request, p: Principal = Depends(staff_any)):
    body = await json_object(request)
    to, note = body.get("to"), body.get("note")
    if to not in ts.STATUSES:
        raise ApiError(422, "VALIDATION_ERROR", f"to must be one of {', '.join(ts.STATUSES)}")
    if note is not None and (not isinstance(note, str) or len(note) > ts.MAX_NOTE):
        raise ApiError(422, "VALIDATION_ERROR", "note must be a string of at most 2000 characters")
    tid = parse_id(ticket_id)
    if tid is None:
        raise ApiError(404, "TICKET_NOT_FOUND", "Ticket not found")
    return await run_in_threadpool(ts.transition_ticket, tid, to, note, p)


@app.get("/api/staff/tickets/{ticket_id}/courier-rates")
async def courier_rates(ticket_id: str, _: Principal = Depends(staff_any)):
    tid = parse_id(ticket_id)
    if tid is None:
        raise ApiError(404, "TICKET_NOT_FOUND", "Ticket not found")

    def load():
        with db.tx() as conn:
            t = conn.execute("SELECT t.status, o.zip, (SELECT COALESCE(SUM(quantity), 0)::int FROM ticket_items WHERE ticket_id = t.id) AS units "
                             "FROM tickets t JOIN orders o ON o.id = t.order_id WHERE t.id = %s", (tid,)).fetchone()
        return t
    t = await run_in_threadpool(load)
    if not t:
        raise ApiError(404, "TICKET_NOT_FOUND", "Ticket not found")
    if t["status"] != "WAREHOUSE_PENDING":
        raise ApiError(409, "INVALID_STATE", "Courier rates are only available for WAREHOUSE_PENDING tickets")
    return await couriers.fetch_rates(t["zip"] or settings.pickup_pincode_fallback, t["units"])


@app.post("/api/staff/tickets/{ticket_id}/refund")
async def refund(ticket_id: str, request: Request, p: Principal = Depends(admin_only)):
    key = idempotency_key(request)
    tid = parse_id(ticket_id)
    if tid is None:
        raise ApiError(404, "TICKET_NOT_FOUND", "Ticket not found")
    return await run_in_threadpool(ts.refund_ticket, tid, key, p)
