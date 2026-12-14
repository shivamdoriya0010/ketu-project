import datetime as dt

from . import gst
from .db import tx
from .tickets_service import iso


def my_orders(phone: str) -> list[dict]:
    now = dt.datetime.now(dt.timezone.utc)
    with tx() as conn:
        orders = conn.execute("SELECT * FROM orders WHERE phone = %s ORDER BY created_at DESC NULLS LAST, id DESC", (phone,)).fetchall()
        if not orders:
            return []
        ids = [o["id"] for o in orders]
        lines: dict[int, list] = {i: [] for i in ids}
        for ln in conn.execute("SELECT * FROM order_lines WHERE order_id = ANY(%s) ORDER BY position, line_item_id", (ids,)):
            lines[ln["order_id"]].append(ln)
        used = {(r["order_id"], r["line_item_id"]): r["used"] for r in conn.execute(
            "SELECT t.order_id, ti.line_item_id, SUM(ti.quantity)::int AS used FROM ticket_items ti JOIN tickets t ON t.id = ti.ticket_id "
            "WHERE t.order_id = ANY(%s) AND t.status <> 'REJECTED' GROUP BY t.order_id, ti.line_item_id", (ids,))}
    out = []
    for o in orders:
        ls = []
        for ln in lines[o["id"]]:
            returnable, reason = gst.line_eligibility(delivered_at=o["delivered_at"], quantity=ln["quantity"],
                                                      units_in_open_tickets=used.get((o["id"], ln["line_item_id"]), 0), now=now)
            ls.append({"line_item_id": ln["line_item_id"], "sku": ln["sku"], "title": ln["title"], "quantity": ln["quantity"],
                       "returnable_quantity": returnable, "eligible": reason is None, "ineligible_reason": reason,
                       # extras for the portal (contract allows extra fields)
                       "product_type": ln["product_type"], "unit_price_paise": ln["price_paise"],
                       "total_discount_paise": ln["total_discount_paise"]})
        out.append({"order_id": o["id"], "name": o["name"], "delivered_at": iso(o["delivered_at"]), "lines": ls,
                    "created_at": iso(o["created_at"])})
    return out
