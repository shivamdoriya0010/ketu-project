"""Ticket domain logic: serialisation, validation, lodging, transitions, refund."""
import datetime as dt
import hashlib
import json
import logging

import httpx
from psycopg.types.json import Jsonb

from . import gst
from .config import settings
from .db import tx
from .deps import MAX_BIGINT, Principal
from .errors import ApiError

log = logging.getLogger("returndesk")

REASONS = ("WRONG_SIZE", "DEFECTIVE", "QUALITY_ISSUE", "OTHER")
STATUSES = ("LODGED", "WAREHOUSE_PENDING", "TO_BE_REFUNDED", "CLOSED", "REJECTED")
MAX_NOTE = 2000

# (from, to) -> roles allowed
TRANSITIONS = {
    ("LODGED", "WAREHOUSE_PENDING"): {"SUPPORT", "ADMIN"},
    ("LODGED", "REJECTED"): {"SUPPORT", "ADMIN"},
    ("WAREHOUSE_PENDING", "TO_BE_REFUNDED"): {"WAREHOUSE", "ADMIN"},
}


def iso(t: dt.datetime | None) -> str | None:
    return None if t is None else t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------ serialisation
def ticket_json(row: dict, items: list[dict], *, events: list[dict] | None = None, staff: bool = False) -> dict:
    out = {
        "id": row["id"],
        "order_id": row["order_id"],
        "order_name": row.get("order_name"),
        "type": row["type"],
        "reason": row["reason"],
        "status": row["status"],
        "items": [{"line_item_id": i["line_item_id"], "quantity": i["quantity"]} for i in items],
        "refund": row["refund"],
        "refund_id": row["refund_id"],
        "created_at": iso(row["created_at"]),
        "updated_at": iso(row["updated_at"]),
    }
    if staff:
        out["customer_phone"] = row.get("customer_phone")
        out["note"] = row["note"]
    if events is not None:
        out["history"] = [
            {"from": e["from_status"], "to": e["to_status"], "at": iso(e["created_at"]),
             # staff see every note; customers only see why a return was rejected
             **({"note": e["note"]} if staff or e["to_status"] == "REJECTED" else {})}
            for e in events
        ]
    return out


def load_tickets(conn, where_sql: str, params: tuple, *, with_events=False, staff=False,
                 order_sql="ORDER BY t.created_at DESC, t.id DESC", limit_sql="", limit_params: tuple = ()) -> list[dict]:
    rows = conn.execute(
        f"SELECT t.*, o.name AS order_name, o.phone AS customer_phone FROM tickets t JOIN orders o ON o.id = t.order_id "
        f"WHERE {where_sql} {order_sql} {limit_sql}", params + limit_params).fetchall()
    if not rows:
        return []
    ids = [r["id"] for r in rows]
    items: dict[int, list] = {i: [] for i in ids}
    for it in conn.execute("SELECT ticket_id, line_item_id, quantity FROM ticket_items WHERE ticket_id = ANY(%s) ORDER BY position, line_item_id", (ids,)):
        items[it["ticket_id"]].append(it)
    events: dict[int, list] = {i: [] for i in ids}
    if with_events:
        for ev in conn.execute("SELECT * FROM ticket_events WHERE ticket_id = ANY(%s) ORDER BY id", (ids,)):
            events[ev["ticket_id"]].append(ev)
    return [ticket_json(r, items[r["id"]], events=events[r["id"]] if with_events else None, staff=staff) for r in rows]


def get_ticket(ticket_id: int, principal: Principal) -> dict:
    staff = principal.kind == "STAFF"
    with tx() as conn:
        if staff:
            found = load_tickets(conn, "t.id = %s", (ticket_id,), with_events=True, staff=True)
        else:
            found = load_tickets(conn, "t.id = %s AND o.phone = %s", (ticket_id, principal.phone), with_events=True)
    if not found:
        raise ApiError(404, "TICKET_NOT_FOUND", "Ticket not found")
    return found[0]


# ------------------------------------------------------------------ lodging a return
def validate_ticket_body(body: dict) -> dict:
    """Shape validation (422). Returns a cleaned dict."""
    if body.get("type") != "RETURN":
        raise ApiError(422, "VALIDATION_ERROR", "type must be RETURN")
    if body.get("reason") not in REASONS:
        raise ApiError(422, "VALIDATION_ERROR", f"reason must be one of {', '.join(REASONS)}")
    order_id = body.get("order_id")
    if isinstance(order_id, bool) or not isinstance(order_id, int) or not (0 < order_id <= MAX_BIGINT):
        raise ApiError(422, "VALIDATION_ERROR", "order_id must be an integer")
    note = body.get("note")
    if note is not None and (not isinstance(note, str) or len(note) > MAX_NOTE):
        raise ApiError(422, "VALIDATION_ERROR", "note must be a string of at most 2000 characters")
    items = body.get("items")
    if not isinstance(items, list) or not items or len(items) > 200:
        raise ApiError(422, "VALIDATION_ERROR", "items must be a non-empty list")
    clean, seen = [], set()
    for it in items:
        if not isinstance(it, dict):
            raise ApiError(422, "VALIDATION_ERROR", "each item must be an object")
        lid, qty = it.get("line_item_id"), it.get("quantity")
        if isinstance(lid, bool) or not isinstance(lid, int) or not (0 < lid <= MAX_BIGINT):
            raise ApiError(422, "VALIDATION_ERROR", "line_item_id must be an integer")
        if isinstance(qty, bool) or not isinstance(qty, int) or qty < 1 or qty > 1_000_000:
            raise ApiError(422, "VALIDATION_ERROR", "quantity must be an integer >= 1")
        if lid in seen:
            raise ApiError(422, "VALIDATION_ERROR", "duplicate line_item_id in items")
        seen.add(lid)
        clean.append({"line_item_id": lid, "quantity": qty})
    return {"order_id": order_id, "reason": body["reason"], "note": note, "items": clean}


def _check_order_for_return(conn, clean: dict, phone: str, *, lock: bool) -> tuple[dict, dict, dict]:
    """Applies the contract's validation order. Returns (order, lines_by_id, refund)."""
    order = conn.execute(
        "SELECT * FROM orders WHERE id = %s AND phone = %s" + (" FOR UPDATE" if lock else ""),
        (clean["order_id"], phone)).fetchone()
    if not order:
        raise ApiError(404, "ORDER_NOT_FOUND", "Order not found")
    lines = {r["line_item_id"]: r for r in conn.execute("SELECT * FROM order_lines WHERE order_id = %s", (order["id"],))}
    for it in clean["items"]:
        if it["line_item_id"] not in lines:
            raise ApiError(422, "VALIDATION_ERROR", f"Unknown line_item_id {it['line_item_id']}")
    now = dt.datetime.now(dt.timezone.utc)
    if order["delivered_at"] is None:
        raise ApiError(422, "NOT_DELIVERED", "This order has not been delivered yet")
    if now - order["delivered_at"] > gst.RETURN_WINDOW:
        raise ApiError(422, "OUTSIDE_RETURN_WINDOW", "The 15-day return window has passed")
    used = {r["line_item_id"]: r["used"] for r in conn.execute(
        "SELECT ti.line_item_id, SUM(ti.quantity)::int AS used FROM ticket_items ti JOIN tickets t ON t.id = ti.ticket_id "
        "WHERE t.order_id = %s AND t.status <> 'REJECTED' GROUP BY ti.line_item_id", (order["id"],))}
    for it in clean["items"]:
        ln = lines[it["line_item_id"]]
        if it["quantity"] > ln["quantity"] - used.get(it["line_item_id"], 0):
            raise ApiError(422, "QUANTITY_EXCEEDS_RETURNABLE", f"Only {max(ln['quantity'] - used.get(it['line_item_id'], 0), 0)} unit(s) of line {it['line_item_id']} can still be returned")
    by_id = {lid: {"price_paise": l["price_paise"], "total_discount_paise": l["total_discount_paise"],
                   "quantity": l["quantity"], "product_type": l["product_type"]} for lid, l in lines.items()}
    refund = gst.compute_refund(by_id, clean["items"], order["province_code"])
    return order, lines, refund


def preview_refund(clean: dict, principal: Principal) -> dict:
    with tx() as conn:
        _, _, refund = _check_order_for_return(conn, clean, principal.phone, lock=False)
    return refund


def lodge_ticket(clean: dict, key: str, principal: Principal) -> tuple[int, dict]:
    request_hash = hashlib.sha256(json.dumps(clean, sort_keys=True).encode()).hexdigest()
    scope = f"ticket:{principal.phone}"
    with tx() as conn:
        # Serialise lodging per order: lock the order row so two simultaneous requests cannot both
        # pass the returnable-quantity check. (Order not found / not yours -> 404 below.)
        order = conn.execute("SELECT id FROM orders WHERE id = %s AND phone = %s FOR UPDATE", (clean["order_id"], principal.phone)).fetchone()
        if order:
            prior = conn.execute("SELECT * FROM idempotency_keys WHERE scope = %s AND key = %s", (scope, key)).fetchone()
            if prior:
                if prior["request_hash"] != request_hash:
                    raise ApiError(422, "VALIDATION_ERROR", "Idempotency-Key was already used with a different request")
                return 200, prior["response"]
        order, _, refund = _check_order_for_return(conn, clean, principal.phone, lock=False)
        t = conn.execute(
            "INSERT INTO tickets (order_id, type, reason, status, note, refund_amount_paise, refund) "
            "VALUES (%s, 'RETURN', %s, 'LODGED', %s, %s, %s) RETURNING id",
            (order["id"], clean["reason"], clean["note"], refund["amount_paise"], Jsonb(refund))).fetchone()
        for pos, it in enumerate(clean["items"]):
            conn.execute("INSERT INTO ticket_items (ticket_id, line_item_id, position, quantity) VALUES (%s,%s,%s,%s)",
                         (t["id"], it["line_item_id"], pos, it["quantity"]))
        conn.execute("INSERT INTO ticket_events (ticket_id, from_status, to_status, actor, note) VALUES (%s, NULL, 'LODGED', %s, %s)",
                     (t["id"], principal.actor, clean["note"]))
        ticket = load_tickets(conn, "t.id = %s", (t["id"],), with_events=True)[0]
        conn.execute("INSERT INTO idempotency_keys (scope, key, request_hash, ticket_id, status_code, response) VALUES (%s,%s,%s,%s,%s,%s)",
                     (scope, key, request_hash, t["id"], 201, Jsonb(ticket)))
    return 201, ticket


# ------------------------------------------------------------------ staff: transitions
def transition_ticket(ticket_id: int, to: str, note: str | None, principal: Principal) -> dict:
    with tx() as conn:
        row = conn.execute("SELECT status FROM tickets WHERE id = %s", (ticket_id,)).fetchone()
        if not row:
            raise ApiError(404, "TICKET_NOT_FOUND", "Ticket not found")
        frm = row["status"]
        allowed = TRANSITIONS.get((frm, to))
        if allowed is None:
            raise ApiError(409, "INVALID_TRANSITION", f"Cannot move a ticket from {frm} to {to}")
        if principal.role not in allowed:
            raise ApiError(403, "FORBIDDEN", f"{principal.role} cannot move a ticket from {frm} to {to}")
        if to == "REJECTED" and not (note and note.strip()):
            raise ApiError(422, "NOTE_REQUIRED", "A note is required when rejecting a return")
        # Compare-and-set: of two simultaneous identical transitions, exactly one UPDATE matches.
        changed = conn.execute("UPDATE tickets SET status = %s, updated_at = date_trunc('second', now()), "
                               "note = COALESCE(%s, note) WHERE id = %s AND status = %s RETURNING id",
                               (to, note, ticket_id, frm)).fetchone()
        if not changed:
            raise ApiError(409, "INVALID_TRANSITION", "The ticket was changed by someone else")
        conn.execute("INSERT INTO ticket_events (ticket_id, from_status, to_status, actor, note) VALUES (%s,%s,%s,%s,%s)",
                     (ticket_id, frm, to, principal.actor, note))
        return load_tickets(conn, "t.id = %s", (ticket_id,), with_events=True, staff=True)[0]


def list_staff_tickets(status: str | None, q: str | None, page: int, page_size: int) -> dict:
    where, params = ["TRUE"], []
    if status:
        where.append("t.status = %s")
        params.append(status)
    if q:
        # position() is a literal substring test: %, _ and ' carry no special meaning.
        where.append("(position(lower(%s) in lower(o.name)) > 0 OR position(lower(%s) in lower(o.phone)) > 0)")
        params += [q, q]
    w = " AND ".join(where)
    with tx() as conn:
        total = conn.execute(f"SELECT count(*) AS c FROM tickets t JOIN orders o ON o.id = t.order_id WHERE {w}", tuple(params)).fetchone()["c"]
        items = load_tickets(conn, w, tuple(params), staff=True, limit_sql="LIMIT %s OFFSET %s",
                             limit_params=(page_size, (page - 1) * page_size))
    return {"items": items, "page": page, "page_size": page_size, "total": total}


# ------------------------------------------------------------------ staff: refund
def refund_ticket(ticket_id: int, key: str, principal: Principal) -> dict:
    """Pays out exactly once.

    The ticket row is locked (FOR UPDATE) for the whole operation, including the Razorpay call, so a second
    admin (different key) blocks, then sees CLOSED and gets 409. The same key replays the stored response.
    On a Razorpay failure the transaction rolls back: ticket stays TO_BE_REFUNDED and can be retried.
    """
    scope = f"refund:{ticket_id}"
    with tx() as conn:
        row = conn.execute("SELECT t.*, o.razorpay_payment_id FROM tickets t JOIN orders o ON o.id = t.order_id "
                           "WHERE t.id = %s FOR UPDATE OF t", (ticket_id,)).fetchone()
        if not row:
            raise ApiError(404, "TICKET_NOT_FOUND", "Ticket not found")
        prior = conn.execute("SELECT response FROM idempotency_keys WHERE scope = %s AND key = %s", (scope, key)).fetchone()
        if prior:
            return prior["response"]
        if row["status"] != "TO_BE_REFUNDED":
            raise ApiError(409, "INVALID_STATE", f"Ticket is {row['status']}; only TO_BE_REFUNDED tickets can be refunded")
        payment_id = row["razorpay_payment_id"]
        if not payment_id:
            raise ApiError(502, "REFUND_FAILED", "Order has no Razorpay payment id to refund against")
        refund_id = _call_razorpay(payment_id, row["refund_amount_paise"], ticket_id)
        conn.execute("UPDATE tickets SET status = 'CLOSED', refund_id = %s, updated_at = date_trunc('second', now()) WHERE id = %s",
                     (refund_id, ticket_id))
        conn.execute("INSERT INTO ticket_events (ticket_id, from_status, to_status, actor, note) VALUES (%s,'TO_BE_REFUNDED','CLOSED',%s,%s)",
                     (ticket_id, principal.actor, f"Refund {refund_id} issued"))
        ticket = load_tickets(conn, "t.id = %s", (ticket_id,), with_events=True, staff=True)[0]
        conn.execute("INSERT INTO idempotency_keys (scope, key, request_hash, ticket_id, status_code, response) VALUES (%s,%s,%s,%s,200,%s)",
                     (scope, key, str(ticket_id), ticket_id, Jsonb(ticket)))
        return ticket


def _call_razorpay(payment_id: str, amount_paise: int, ticket_id: int) -> str:
    auth = (settings.razorpay_key_id, settings.razorpay_key_secret) if settings.razorpay_key_id else None
    try:
        r = httpx.post(f"{settings.razorpay_api_url}/payments/{payment_id}/refund",
                       json={"amount": amount_paise, "notes": {"ticket_id": ticket_id}},
                       headers={"X-Refund-Idempotency": f"returndesk-ticket-{ticket_id}"},  # real Razorpay dedupes on this
                       auth=auth, timeout=httpx.Timeout(20.0, connect=3.0))
    except httpx.HTTPError as exc:
        log.warning("razorpay call failed for ticket %s: %s", ticket_id, exc)
        raise ApiError(502, "REFUND_FAILED", "Could not reach the payment gateway; the ticket is unchanged, please retry")
    if r.status_code // 100 != 2:
        log.warning("razorpay returned %s for ticket %s", r.status_code, ticket_id)
        raise ApiError(502, "REFUND_FAILED", "The payment gateway rejected the refund; the ticket is unchanged, please retry")
    try:
        data = r.json()
        rid, status = data["id"], data.get("status")
    except Exception:
        raise ApiError(502, "REFUND_FAILED", "Unexpected response from the payment gateway")
    if not isinstance(rid, str) or not rid or status == "failed":
        raise ApiError(502, "REFUND_FAILED", "The payment gateway did not confirm the refund")
    return rid
