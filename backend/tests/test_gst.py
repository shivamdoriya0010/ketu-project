"""Unit tests for the GST refund calculation (pure functions, no DB). Run: cd backend && pytest tests"""
import datetime as dt
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from app import gst  # noqa: E402
from app.phone import normalize_phone  # noqa: E402


def line(price="1299.00", disc="0.00", qty=2, ptype="SHIRT"):
    return {"price_paise": gst.rupees_to_paise(price), "total_discount_paise": gst.rupees_to_paise(disc),
            "quantity": qty, "product_type": ptype}


def refund(k, prov="HR", **kw):
    ln = line(**kw)
    return gst.refund_line(price_paise=ln["price_paise"], total_discount_paise=ln["total_discount_paise"], quantity=ln["quantity"],
                           product_type=ln["product_type"], k=k, province_code=prov)


# ---- money
@pytest.mark.parametrize("s,p", [("1299.00", 129900), ("0.00", 0), ("10", 1000), ("0.5", 50), ("1299.99", 129999), ("2500.01", 250001)])
def test_rupees_to_paise_exact(s, p):
    assert gst.rupees_to_paise(s) == p


@pytest.mark.parametrize("bad", ["1.234", "-1.00", "abc", "", "1,299.00", 12.5, None, True, "1e3"])
def test_rupees_to_paise_rejects(bad):
    with pytest.raises(gst.MoneyError):
        gst.rupees_to_paise(bad)


def test_half_up_rounding():
    assert gst.div_round_half_up(1, 2) == 1      # 0.5 -> 1
    assert gst.div_round_half_up(3, 2) == 2      # 1.5 -> 2
    assert gst.div_round_half_up(5, 3) == 2      # 1.67 -> 2
    assert gst.div_round_half_up(4, 3) == 1      # 1.33 -> 1
    assert gst.div_round_half_up(0, 7) == 0


# ---- the contract's worked example
def test_worked_example_haryana():
    r = refund(1, "HR")
    assert (r["amount_paise"], r["gst_rate"], r["taxable_paise"]) == (129900, 5, 123714)
    assert (r["cgst_paise"], r["sgst_paise"], r["igst_paise"]) == (3093, 3093, 0)


def test_interstate_is_all_igst():
    r = refund(1, "DL")
    assert (r["cgst_paise"], r["sgst_paise"], r["igst_paise"]) == (0, 0, 6186)


def test_odd_tax_gives_sgst_the_extra_paisa():
    # 1299.00 + 5% -> tax 6186 even. Use 100.00 x1: taxable 9524, tax 476 (even); 99.99: taxable 9523, tax 476.
    r = refund(1, "HR", price="1.99", qty=1)  # amount 199, taxable round(199*100/105)=190, tax 9
    assert r["cgst_paise"] == 4 and r["sgst_paise"] == 5 and r["cgst_paise"] + r["sgst_paise"] == r["amount_paise"] - r["taxable_paise"]


def test_split_always_sums_to_tax():
    for price in range(100, 3000, 37):
        r = refund(1, "HR", price=f"{price}.{price % 100:02d}", qty=1)
        assert r["cgst_paise"] + r["sgst_paise"] + r["igst_paise"] == r["amount_paise"] - r["taxable_paise"]


# ---- partial refunds and discounts
def test_partial_refund_prorates_discount_with_half_up():
    # 3 x 100.00, discount 0.01 -> line_paid 29999; k=1 -> 29999/3 = 9999.67 -> 10000
    r = refund(1, "DL", price="100.00", disc="0.01", qty=3)
    assert r["amount_paise"] == 10000
    # k=2 -> 59998/3 = 19999.33 -> 19999
    assert refund(2, "DL", price="100.00", disc="0.01", qty=3)["amount_paise"] == 19999


def test_exact_half_paisa_rounds_up():
    # 1 x 0.01 split over qty 2, k=1: 1*1/2 = 0.5 -> 1
    ln = dict(price_paise=1, total_discount_paise=0, quantity=2, product_type="SHIRT")
    assert gst.refund_line(**ln, k=1, province_code="DL")["amount_paise"] == 1


def test_full_return_equals_line_paid():
    r = refund(2, "DL", price="1499.00", disc="150.00", qty=2)
    assert r["amount_paise"] == 149900 * 2 - 15000


# ---- GST rate rules
def test_belt_is_always_18():
    assert refund(1, "DL", price="499.00", qty=1, ptype="BELT")["gst_rate"] == 18
    assert refund(1, "DL", price="499.00", qty=1, ptype="belt")["gst_rate"] == 18


def test_threshold_is_strictly_greater_than_2500():
    assert refund(1, "DL", price="2500.00", qty=1)["gst_rate"] == 5
    assert refund(1, "DL", price="2500.01", qty=1)["gst_rate"] == 18


def test_threshold_uses_discounted_unit_price():
    # 2 x 2600 with 200 off in total -> 2500/unit -> 5%
    assert refund(1, "DL", price="2600.00", disc="200.00", qty=2, ptype="BLAZER")["gst_rate"] == 5
    # 2 x 2600 with 199.99 off -> 2500.005/unit -> 18% (exact compare, no float/rounding)
    assert refund(1, "DL", price="2600.00", disc="199.99", qty=2, ptype="BLAZER")["gst_rate"] == 18


def test_rate_18_maths():
    r = refund(1, "HR", price="3000.00", qty=1, ptype="BLAZER")  # 300000 -> taxable 254237, tax 45763
    assert (r["gst_rate"], r["taxable_paise"]) == (18, 254237)
    assert (r["cgst_paise"], r["sgst_paise"]) == (22881, 22882)


def test_zero_value_line():
    r = refund(1, "HR", price="0.00", qty=1)
    assert r["amount_paise"] == 0 and r["taxable_paise"] == 0


def test_province_match_is_hr_only():
    assert refund(1, "hr")["igst_paise"] == 0
    assert refund(1, None)["igst_paise"] > 0
    assert refund(1, "HP")["igst_paise"] > 0


def test_compute_refund_sums_lines():
    lines = {1: line(), 2: line(price="1499.00", disc="150.00", qty=1, ptype="TROUSER")}
    out = gst.compute_refund(lines, [{"line_item_id": 1, "quantity": 1}, {"line_item_id": 2, "quantity": 1}], "DL")
    assert out["amount_paise"] == 129900 + 134900
    assert [l["line_item_id"] for l in out["lines"]] == [1, 2]


# ---- eligibility
NOW = dt.datetime(2026, 12, 20, 12, 0, tzinfo=dt.timezone.utc)


def elig(delivered, qty=2, used=0):
    return gst.line_eligibility(delivered_at=delivered, quantity=qty, units_in_open_tickets=used, now=NOW)


def test_eligibility_rules():
    assert elig(None) == (2, "NOT_DELIVERED")
    assert elig(NOW - dt.timedelta(days=15)) == (2, None)                       # exactly 15x24h is still inside
    assert elig(NOW - dt.timedelta(days=15, seconds=1)) == (2, "OUTSIDE_RETURN_WINDOW")
    assert elig(NOW - dt.timedelta(days=1), used=2) == (0, "FULLY_RETURNED")
    assert elig(NOW - dt.timedelta(days=1), used=1) == (1, None)
    assert elig(NOW - dt.timedelta(days=30), used=2) == (0, "OUTSIDE_RETURN_WINDOW")  # window beats fully-returned


# ---- phone
@pytest.mark.parametrize("raw", ["+91 98765 43210", "919876543210", "09876543210", "98765-43210", "9876543210", "+919876543210",
                                 " (98765) 43210 ", "0091 98765 43210"])
def test_phone_valid(raw):
    assert normalize_phone(raw) == "+919876543210"


@pytest.mark.parametrize("raw", ["5876543210", "987654321", "98765432101", "+449876543210", "abcdefghij", "", None, 9876543210,
                                 "+91+9876543210", "98765 43210 x", "1234567890"])
def test_phone_invalid(raw):
    assert normalize_phone(raw) is None
