"""Money parsing, return eligibility and KOTU's GST refund maths.

Everything here is pure (no I/O) and works in integer paise. Nothing goes through float.
"Round" means round half up, implemented with integer arithmetic.
"""
from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal, InvalidOperation

RETURN_WINDOW = dt.timedelta(days=15)
HIGH_VALUE_UNIT_PAISE = 250_000  # Rs 2,500
WAREHOUSE_STATE = "HR"

_RUPEES = re.compile(r"^\d{1,12}(\.\d{1,2})?$")


class MoneyError(ValueError):
    pass


def rupees_to_paise(value) -> int:
    """'1299.00' -> 129900. Accepts rupee strings (or ints) only; never floats."""
    if isinstance(value, bool):
        raise MoneyError("invalid money value")
    if isinstance(value, int):
        if value < 0:
            raise MoneyError("negative money value")
        return value * 100
    if not isinstance(value, str) or not _RUPEES.match(value.strip()):
        raise MoneyError(f"invalid money value: {value!r}")
    try:
        d = Decimal(value.strip())
    except InvalidOperation as exc:  # pragma: no cover - regex already guards this
        raise MoneyError(str(exc))
    return int(d * 100)


def div_round_half_up(numerator: int, denominator: int) -> int:
    """round(numerator / denominator) half-up, for non-negative numerator, positive denominator."""
    if denominator <= 0 or numerator < 0:
        raise ValueError("expects non-negative numerator and positive denominator")
    return (2 * numerator + denominator) // (2 * denominator)


def gst_rate_for(product_type: str | None, line_paid_paise: int, quantity: int) -> int:
    """18% for belts or discounted unit price > Rs 2,500; otherwise 5%."""
    if (product_type or "").strip().upper() == "BELT":
        return 18
    # line_paid/quantity > 250000  <=>  line_paid > 250000*quantity  (exact, no division)
    if line_paid_paise > HIGH_VALUE_UNIT_PAISE * quantity:
        return 18
    return 5


def refund_line(*, price_paise: int, total_discount_paise: int, quantity: int, product_type: str | None,
                k: int, province_code: str | None) -> dict:
    """Refund breakdown for returning k units of one order line."""
    line_paid = price_paise * quantity - total_discount_paise
    if line_paid < 0:
        raise ValueError("discount exceeds line value")
    amount = div_round_half_up(line_paid * k, quantity)
    rate = gst_rate_for(product_type, line_paid, quantity)
    taxable = div_round_half_up(amount * 100, 100 + rate)
    tax = amount - taxable
    if (province_code or "").strip().upper() == WAREHOUSE_STATE:
        cgst = tax // 2
        sgst = tax - cgst
        igst = 0
    else:
        cgst = sgst = 0
        igst = tax
    return {
        "quantity": k,
        "amount_paise": amount,
        "gst_rate": rate,
        "taxable_paise": taxable,
        "cgst_paise": cgst,
        "sgst_paise": sgst,
        "igst_paise": igst,
    }


def compute_refund(lines_by_id: dict, items: list[dict], province_code: str | None) -> dict:
    """lines_by_id: {line_item_id: {price_paise, total_discount_paise, quantity, product_type}}
    items: [{line_item_id, quantity}]. Shipping is never refunded."""
    out = []
    total = 0
    for it in items:
        ln = lines_by_id[it["line_item_id"]]
        r = refund_line(price_paise=ln["price_paise"], total_discount_paise=ln["total_discount_paise"],
                        quantity=ln["quantity"], product_type=ln["product_type"], k=it["quantity"],
                        province_code=province_code)
        r = {"line_item_id": it["line_item_id"], **r}
        out.append(r)
        total += r["amount_paise"]
    return {"amount_paise": total, "lines": out}


def line_eligibility(*, delivered_at: dt.datetime | None, quantity: int, units_in_open_tickets: int,
                     now: dt.datetime) -> tuple[int, str | None]:
    """Returns (returnable_quantity, ineligible_reason). Reason priority follows the contract table."""
    returnable = max(quantity - units_in_open_tickets, 0)
    if delivered_at is None:
        return returnable, "NOT_DELIVERED"
    if now - delivered_at > RETURN_WINDOW:
        return returnable, "OUTSIDE_RETURN_WINDOW"
    if returnable == 0:
        return returnable, "FULLY_RETURNED"
    return returnable, None
