"""Shopify order webhook: HMAC over the raw body, idempotent on X-Shopify-Webhook-Id, upsert on order id."""
import datetime as dt

from psycopg.types.json import Jsonb  # noqa: F401  (kept for symmetry with other modules)

from . import gst
from .db import tx
from .deps import MAX_BIGINT, parse_json_bytes
from .errors import ApiError
from .phone import normalize_phone


def _bad(msg: str) -> ApiError:
    return ApiError(400, "INVALID_PAYLOAD", msg)


def _str(v, field, *, required=False, max_len=500) -> str | None:
    if v is None:
        if required:
            raise _bad(f"{field} is required")
        return None
    if not isinstance(v, str) or len(v) > max_len:
        raise _bad(f"{field} must be a string")
    if required and not v.strip():
        raise _bad(f"{field} is required")
    return v


def _int_id(v, field) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not (0 < v <= MAX_BIGINT):
        raise _bad(f"{field} must be a positive integer")
    return v


def _ts(v, field, *, required=False) -> dt.datetime | None:
    if v is None:
        if required:
            raise _bad(f"{field} is required")
        return None
    if not isinstance(v, str):
        raise _bad(f"{field} must be an ISO-8601 string")
    try:
        t = dt.datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
    except ValueError:
        raise _bad(f"{field} is not a valid ISO-8601 timestamp")
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.astimezone(dt.timezone.utc)


def parse_order(raw: bytes) -> dict:
    data = parse_json_bytes(raw)
    if not isinstance(data, dict):
        raise _bad("payload must be a JSON object")
    order_id = _int_id(data.get("id"), "id")
    name = _str(data.get("name"), "name", required=True, max_len=100)
    phone = normalize_phone(data.get("phone"))
    if phone is None:
        raise _bad("phone is not a valid Indian mobile number")
    addr = data.get("shipping_address")
    if addr is None:
        addr = {}
    if not isinstance(addr, dict):
        raise _bad("shipping_address must be an object")
    lines_in = data.get("line_items")
    if not isinstance(lines_in, list) or not lines_in or len(lines_in) > 500:
        raise _bad("line_items must be a non-empty list")
    lines, seen = [], set()
    for li in lines_in:
        if not isinstance(li, dict):
            raise _bad("line item must be an object")
        lid = _int_id(li.get("id"), "line_items[].id")
        if lid in seen:
            raise _bad("duplicate line item id")
        seen.add(lid)
        qty = li.get("quantity")
        if isinstance(qty, bool) or not isinstance(qty, int) or not (0 < qty <= 100_000):
            raise _bad("line_items[].quantity must be a positive integer")
        try:
            price = gst.rupees_to_paise(li.get("price"))
            disc = gst.rupees_to_paise(li.get("total_discount", "0.00"))
        except gst.MoneyError as exc:
            raise _bad(str(exc))
        if disc > price * qty:
            raise _bad("total_discount exceeds the line value")
        lines.append({"line_item_id": lid, "sku": _str(li.get("sku"), "sku") or "", "title": _str(li.get("title"), "title") or "",
                      "product_type": _str(li.get("product_type"), "product_type") or "", "quantity": qty,
                      "price_paise": price, "total_discount_paise": disc})
    pay = data.get("razorpay_payment_id")
    if pay is not None and (not isinstance(pay, str) or not pay.replace("_", "").isalnum() or len(pay) > 64):
        raise _bad("razorpay_payment_id is invalid")
    return {
        "id": order_id, "name": name, "phone": phone, "email": _str(data.get("email"), "email"),
        "created_at": _ts(data.get("created_at"), "created_at"), "delivered_at": _ts(data.get("delivered_at"), "delivered_at"),
        "razorpay_payment_id": pay,
        "province_code": _str(addr.get("province_code"), "province_code", max_len=10),
        "city": _str(addr.get("city"), "city"), "zip": _str(addr.get("zip"), "zip", max_len=20),
        "lines": lines,
    }


def ingest(webhook_id: str, o: dict) -> tuple[int, bool]:
    """Returns (order_id, duplicate)."""
    with tx() as conn:
        claimed = conn.execute("INSERT INTO webhook_events (webhook_id, order_id) VALUES (%s, %s) ON CONFLICT DO NOTHING RETURNING webhook_id",
                               (webhook_id, o["id"])).fetchone()
        if not claimed:  # same delivery id seen before: no side effects
            prior = conn.execute("SELECT order_id FROM webhook_events WHERE webhook_id = %s", (webhook_id,)).fetchone()
            return prior["order_id"], True
        conn.execute(
            "INSERT INTO orders (id, name, phone, email, created_at, delivered_at, razorpay_payment_id, province_code, city, zip) "
            "VALUES (%(id)s,%(name)s,%(phone)s,%(email)s,%(created_at)s,%(delivered_at)s,%(razorpay_payment_id)s,%(province_code)s,%(city)s,%(zip)s) "
            "ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name, phone=EXCLUDED.phone, email=EXCLUDED.email, created_at=EXCLUDED.created_at, "
            "delivered_at=EXCLUDED.delivered_at, razorpay_payment_id=EXCLUDED.razorpay_payment_id, province_code=EXCLUDED.province_code, "
            "city=EXCLUDED.city, zip=EXCLUDED.zip, updated_at=now()", o)
        for pos, ln in enumerate(o["lines"]):
            conn.execute(
                "INSERT INTO order_lines (order_id, line_item_id, position, sku, title, product_type, quantity, price_paise, total_discount_paise) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (order_id, line_item_id) DO UPDATE SET position=EXCLUDED.position, sku=EXCLUDED.sku, "
                "title=EXCLUDED.title, product_type=EXCLUDED.product_type, quantity=EXCLUDED.quantity, price_paise=EXCLUDED.price_paise, "
                "total_discount_paise=EXCLUDED.total_discount_paise",
                (o["id"], ln["line_item_id"], pos, ln["sku"], ln["title"], ln["product_type"], ln["quantity"], ln["price_paise"], ln["total_discount_paise"]))
        # drop lines Shopify removed, unless a ticket already refers to them
        conn.execute("DELETE FROM order_lines WHERE order_id = %s AND line_item_id <> ALL(%s) AND line_item_id NOT IN "
                     "(SELECT ti.line_item_id FROM ticket_items ti JOIN tickets t ON t.id = ti.ticket_id WHERE t.order_id = %s)",
                     (o["id"], [l["line_item_id"] for l in o["lines"]], o["id"]))
        return o["id"], False
