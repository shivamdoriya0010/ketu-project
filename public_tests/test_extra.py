"""Extra acceptance-style tests written by the candidate (edge cases, security, concurrency, failures).
Uses the kit's fixtures. Run exactly like the public tests."""
import base64
import concurrent.futures as cf
import datetime as dt
import hashlib
import hmac
import json
import time
import uuid

import pytest
from conftest import (BASE, SECRET, advance_to_warehouse, err_code, iso, lodge, make_order, now_utc)

CATEGORY = "Extra (candidate)"


def to_warehouse(api, staff, customer, **kw):
    t = lodge(api, customer, **kw)
    advance_to_warehouse(api, staff, t)
    return t


def to_refund_state(api, staff, customer, **kw):
    t = to_warehouse(api, staff, customer, **kw)
    assert api.transition(staff["WAREHOUSE"], t["id"], "TO_BE_REFUNDED").status_code == 200
    return t


# ------------------------------------------------------------------ webhook
def test_webhook_bad_signature(api):
    order, _ = make_order()
    assert err_code(api.send_order(order, secret="wrong")) == "INVALID_SIGNATURE"
    r = api.c.post("/api/webhooks/shopify/orders", content=json.dumps(order), headers={"X-Shopify-Webhook-Id": "x"})
    assert r.status_code == 401 and err_code(r) == "INVALID_SIGNATURE"


def test_webhook_signature_is_over_raw_body(api):
    order, _ = make_order()
    r = api.send_order(order, tamper=lambda raw: raw.replace(b",", b", ", 1))  # same JSON, different bytes
    assert r.status_code == 401


def test_webhook_invalid_payload(api):
    def post(raw):
        sig = base64.b64encode(hmac.new(SECRET.encode(), raw, hashlib.sha256).digest()).decode()
        return api.c.post("/api/webhooks/shopify/orders", content=raw,
                          headers={"X-Shopify-Hmac-Sha256": sig, "X-Shopify-Webhook-Id": str(uuid.uuid4())})
    assert post(b"{not json").status_code == 400
    assert err_code(post(b"[]")) == "INVALID_PAYLOAD"
    order, _ = make_order()
    for mutate in (lambda o: o.pop("id"), lambda o: o.update(phone="12345"), lambda o: o.update(line_items=[]),
                   lambda o: o["line_items"][0].update(price="12.345"), lambda o: o["line_items"][0].update(quantity=0),
                   lambda o: o["line_items"][0].update(price=12.5), lambda o: o["line_items"][0].update(total_discount="99999.00")):
        o = json.loads(json.dumps(order))
        mutate(o)
        r = post(json.dumps(o).encode())
        assert r.status_code == 400 and err_code(r) == "INVALID_PAYLOAD", o


def test_webhook_duplicate_and_upsert(api):
    order, phone = make_order()
    r1 = api.send_order(order, webhook_id="wh-1-" + str(order["id"]))
    assert r1.json() == {"order_id": order["id"], "duplicate": False}
    changed = json.loads(json.dumps(order))
    changed["line_items"][0]["quantity"] = 99  # a replay of the same delivery must NOT apply this
    r2 = api.send_order(changed, webhook_id="wh-1-" + str(order["id"]))
    assert r2.json() == {"order_id": order["id"], "duplicate": True}
    tok = api.customer_token(phone)
    q = api.req("GET", "/api/me/orders", tok).json()["orders"][0]["lines"][0]["quantity"]
    assert q == 2
    changed["line_items"][0]["quantity"] = 3  # a NEW delivery id upserts
    r3 = api.send_order(changed)
    assert r3.json()["duplicate"] is False
    orders = api.req("GET", "/api/me/orders", tok).json()["orders"]
    assert len(orders) == 1 and orders[0]["lines"][0]["quantity"] == 3


@pytest.mark.parametrize("fmt", [lambda p: f"+91 {p[:5]} {p[5:]}", lambda p: f"91{p}", lambda p: f"0{p}", lambda p: f"{p[:5]}-{p[5:]}"])
def test_webhook_phone_formats_match_customer(api, fmt):
    order, phone = make_order(phone_format=fmt)
    assert api.send_order(order).status_code == 200
    tok = api.customer_token(phone)
    assert order["id"] in [o["order_id"] for o in api.req("GET", "/api/me/orders", tok).json()["orders"]]


def test_concurrent_duplicate_webhooks(api):
    order, _ = make_order()
    wid = str(uuid.uuid4())
    with cf.ThreadPoolExecutor(8) as ex:
        rs = list(ex.map(lambda _: api.send_order(order, webhook_id=wid), range(8)))
    assert all(r.status_code == 200 for r in rs)
    assert sorted(r.json()["duplicate"] for r in rs).count(False) == 1


# ------------------------------------------------------------------ auth
def test_auth_edges(api, customer, staff):
    assert api.c.post("/api/auth/otp/request", json={"phone": "12345"}).status_code == 422
    assert err_code(api.c.post("/api/auth/otp/request", json={"phone": "12345"})) == "INVALID_PHONE"
    assert err_code(api.c.post("/api/auth/otp/request", json={})) == "INVALID_PHONE"
    r = api.c.post("/api/auth/otp/verify", json={"phone": customer["phone"], "otp": "000000"})
    assert r.status_code == 401 and err_code(r) == "INVALID_OTP"
    assert api.c.post("/api/auth/otp/request", content=b"{oops", headers={"Content-Type": "application/json"}).status_code == 400
    r = api.c.post("/api/auth/staff/login", json={"email": "support@kotu.test", "password": "nope"})
    assert r.status_code == 401 and err_code(r) == "INVALID_CREDENTIALS"
    r = api.c.post("/api/auth/staff/login", json={"email": "support@kotu.test", "password": "Support@123"})
    assert r.json()["role"] == "SUPPORT" and "password" not in r.text and "hash" not in r.text.lower()
    assert api.c.post("/api/auth/staff/login", json={"email": "x"}).status_code == 422


def test_token_checks(api, customer, staff):
    for h in (None, "Bearer", "Bearer abc", "Basic abc", "Bearer " + customer["token"][:-3] + "abc"):
        r = api.c.get("/api/me/orders", headers={"Authorization": h} if h else {})
        assert r.status_code == 401 and err_code(r) == "UNAUTHENTICATED", h
    assert api.req("GET", "/api/me/orders", staff["SUPPORT"]).status_code == 403
    assert api.req("GET", "/api/staff/tickets", customer["token"]).status_code == 403
    assert api.c.get("/api/staff/tickets").status_code == 401
    # alg=none forgery
    def b(x): return base64.urlsafe_b64encode(json.dumps(x).encode()).rstrip(b"=").decode()
    forged = f"{b({'alg': 'none', 'typ': 'JWT'})}.{b({'sub': 'x', 'role': 'ADMIN', 'exp': 9999999999})}."
    assert api.req("GET", "/api/staff/tickets", forged).status_code == 401


# ------------------------------------------------------------------ my orders / eligibility
def test_my_orders_eligibility(api):
    cases = {"fresh": 1, "old": 15.01, "edge": 14.99, "none": None}
    toks = {}
    for name, days in cases.items():
        o, ph = make_order(delivered_days_ago=days, lines=[{"sku": "S", "title": "S", "product_type": "SHIRT", "quantity": 1, "price": "100.00", "total_discount": "0.00"}])
        assert api.send_order(o).status_code == 200
        toks[name] = (api.customer_token(ph), o)
    reason = lambda n: api.req("GET", "/api/me/orders", toks[n][0]).json()["orders"][0]["lines"][0]["ineligible_reason"]
    assert reason("fresh") is None and reason("edge") is None
    assert reason("old") == "OUTSIDE_RETURN_WINDOW" and reason("none") == "NOT_DELIVERED"


def test_customers_are_isolated(api, customer):
    other, _ = make_order()
    api.send_order(other)
    assert api.req("GET", "/api/me/orders", customer["token"]).json()["orders"][0]["order_id"] == customer["order"]["id"]
    assert len(api.req("GET", "/api/me/orders", customer["token"]).json()["orders"]) == 1


# ------------------------------------------------------------------ lodging
def body(customer, qty=1, line=0, **kw):
    b = {"order_id": customer["order"]["id"], "type": "RETURN", "reason": "WRONG_SIZE",
         "items": [{"line_item_id": customer["order"]["line_items"][line]["id"], "quantity": qty}]}
    b.update(kw)
    return b


def test_lodge_validation_matrix(api, customer):
    t = customer["token"]
    post = lambda b: api.create_ticket(t, b)
    assert post(body(customer, type="EXCHANGE")).status_code == 422
    assert post(body(customer, reason="BORED")).status_code == 422
    assert post(body(customer, items=[])).status_code == 422
    assert post(body(customer, qty=0)).status_code == 422
    assert post(body(customer, qty="1")).status_code == 422
    assert post(body(customer, items=[{"line_item_id": 5, "quantity": 1}])).status_code == 422
    b = body(customer); b.pop("reason")
    assert err_code(post(b)) == "VALIDATION_ERROR"
    assert err_code(post(body(customer, order_id=1))) == "ORDER_NOT_FOUND"
    assert err_code(post(body(customer, qty=3))) == "QUANTITY_EXCEEDS_RETURNABLE"
    r = api.c.post("/api/tickets", headers={"Authorization": f"Bearer {t}"}, json=body(customer))
    assert r.status_code == 400 and err_code(r) == "IDEMPOTENCY_KEY_REQUIRED"
    r = api.c.post("/api/tickets", headers={"Authorization": f"Bearer {t}", "Idempotency-Key": "k", "Content-Type": "application/json"}, content=b"{")
    assert r.status_code == 400


def test_other_customers_order_is_404(api, customer):
    other, ph = make_order()
    api.send_order(other)
    tok = api.customer_token(ph)
    r = api.create_ticket(tok, body(customer))
    assert r.status_code == 404 and err_code(r) == "ORDER_NOT_FOUND"


def test_window_and_not_delivered(api):
    for days, code in ((None, "NOT_DELIVERED"), (16, "OUTSIDE_RETURN_WINDOW")):
        o, ph = make_order(delivered_days_ago=days)
        api.send_order(o)
        c = {"order": o, "token": api.customer_token(ph)}
        assert err_code(api.create_ticket(c["token"], body(c))) == code


def test_returnable_quantity_and_reject_frees_units(api, customer, staff):
    t1 = lodge(api, customer, qty=1)
    t2 = lodge(api, customer, qty=1)
    assert err_code(api.create_ticket(customer["token"], body(customer))) == "QUANTITY_EXCEEDS_RETURNABLE"
    ln = api.req("GET", "/api/me/orders", customer["token"]).json()["orders"][0]["lines"][0]
    assert ln["returnable_quantity"] == 0 and ln["ineligible_reason"] == "FULLY_RETURNED"
    assert api.transition(staff["SUPPORT"], t1["id"], "REJECTED", note="photo does not match").status_code == 200
    ln = api.req("GET", "/api/me/orders", customer["token"]).json()["orders"][0]["lines"][0]
    assert ln["returnable_quantity"] == 1 and ln["eligible"] is True
    assert api.create_ticket(customer["token"], body(customer)).status_code == 201


def test_idempotent_lodge(api, customer):
    key = str(uuid.uuid4())
    r1 = api.create_ticket(customer["token"], body(customer), key=key)
    r2 = api.create_ticket(customer["token"], body(customer), key=key)
    assert r1.status_code == 201 and r2.status_code in (200, 201) and r1.json()["id"] == r2.json()["id"]
    assert api.req("GET", "/api/me/orders", customer["token"]).json()["orders"][0]["lines"][0]["returnable_quantity"] == 1


def test_concurrent_lodge_cannot_over_return(api, customer):
    with cf.ThreadPoolExecutor(6) as ex:
        rs = list(ex.map(lambda _: api.create_ticket(customer["token"], body(customer, qty=2)), range(6)))
    assert sorted(r.status_code for r in rs).count(201) == 1
    assert all(err_code(r) == "QUANTITY_EXCEEDS_RETURNABLE" for r in rs if r.status_code != 201)


def test_concurrent_same_key_creates_one_ticket(api, customer):
    key = str(uuid.uuid4())
    with cf.ThreadPoolExecutor(6) as ex:
        rs = list(ex.map(lambda _: api.create_ticket(customer["token"], body(customer, qty=1), key=key), range(6)))
    assert {r.json()["id"] for r in rs} and len({r.json()["id"] for r in rs}) == 1


def test_gst_in_ticket_haryana_and_belt(api):
    lines = [{"sku": "B", "title": "Belt", "product_type": "BELT", "quantity": 1, "price": "499.00", "total_discount": "0.00"},
             {"sku": "BL", "title": "Blazer", "product_type": "BLAZER", "quantity": 1, "price": "3499.00", "total_discount": "0.00"},
             {"sku": "T", "title": "Trouser", "product_type": "TROUSER", "quantity": 3, "price": "1000.00", "total_discount": "0.01"}]
    o, ph = make_order(province="HR", lines=lines)
    api.send_order(o)
    c = {"order": o, "token": api.customer_token(ph)}
    items = [{"line_item_id": o["line_items"][i]["id"], "quantity": q} for i, q in ((0, 1), (1, 1), (2, 1))]
    r = api.create_ticket(c["token"], {"order_id": o["id"], "type": "RETURN", "reason": "DEFECTIVE", "items": items}).json()
    by = {l["line_item_id"]: l for l in r["refund"]["lines"]}
    belt, blazer, trouser = (by[o["line_items"][i]["id"]] for i in range(3))
    assert belt["gst_rate"] == 18 and belt["amount_paise"] == 49900 and belt["taxable_paise"] == 42288
    assert belt["cgst_paise"] + belt["sgst_paise"] == 7612 and belt["igst_paise"] == 0
    assert blazer["gst_rate"] == 18 and trouser["gst_rate"] == 5 and trouser["amount_paise"] == 100000
    assert r["refund"]["amount_paise"] == sum(l["amount_paise"] for l in r["refund"]["lines"])


# ------------------------------------------------------------------ read ticket
def test_ticket_visibility(api, customer, staff):
    t = lodge(api, customer)
    assert api.req("GET", f"/api/tickets/{t['id']}", customer["token"]).json()["id"] == t["id"]
    assert api.req("GET", f"/api/tickets/{t['id']}", staff["WAREHOUSE"]).status_code == 200
    other, ph = make_order(); api.send_order(other)
    r = api.req("GET", f"/api/tickets/{t['id']}", api.customer_token(ph))
    assert r.status_code == 404 and err_code(r) == "TICKET_NOT_FOUND"
    for bad in ("999999999", "abc", "-1", "99999999999999999999999"):
        assert api.req("GET", f"/api/tickets/{bad}", customer["token"]).status_code == 404
    assert api.c.get(f"/api/tickets/{t['id']}").status_code == 401


# ------------------------------------------------------------------ staff list
def test_staff_list_search_and_paging(api, staff):
    o, ph = make_order(); api.send_order(o)
    c = {"order": o, "token": api.customer_token(ph)}
    for _ in range(2):
        lodge(api, c)
    s = staff["SUPPORT"]
    r = api.req("GET", "/api/staff/tickets", s, params={"q": o["name"]}).json()
    assert r["total"] == 2 and [i["id"] for i in r["items"]] == sorted((i["id"] for i in r["items"]), reverse=True)
    assert api.req("GET", "/api/staff/tickets", s, params={"q": ph}).json()["total"] == 2
    for evil in ("%", "_", "'", "' OR '1'='1", "#KOTU%", "\\"):
        r = api.req("GET", "/api/staff/tickets", s, params={"q": evil})
        assert r.status_code == 200 and r.json()["total"] == 0, evil
    r = api.req("GET", "/api/staff/tickets", s, params={"q": o["name"], "page_size": 1, "page": 2}).json()
    assert len(r["items"]) == 1 and r["page"] == 2 and r["page_size"] == 1 and r["total"] == 2
    assert api.req("GET", "/api/staff/tickets", s, params={"page_size": 5000}).json()["page_size"] == 100
    assert api.req("GET", "/api/staff/tickets", s, params={"status": "NOPE"}).status_code == 422
    assert api.req("GET", "/api/staff/tickets", s, params={"status": "LODGED", "q": o["name"]}).json()["total"] == 2


# ------------------------------------------------------------------ state machine
def test_transition_rules(api, customer, staff):
    t = lodge(api, customer)
    tid = t["id"]
    assert api.transition(staff["WAREHOUSE"], tid, "WAREHOUSE_PENDING").status_code == 403
    assert api.transition(staff["SUPPORT"], tid, "TO_BE_REFUNDED").status_code == 409
    assert api.transition(staff["SUPPORT"], tid, "CLOSED").status_code == 409
    assert api.transition(staff["SUPPORT"], tid, "LODGED").status_code == 409
    assert api.transition(staff["SUPPORT"], tid, "BOGUS").status_code == 422
    r = api.transition(staff["SUPPORT"], tid, "REJECTED")
    assert r.status_code == 422 and err_code(r) == "NOTE_REQUIRED"
    assert err_code(api.transition(staff["SUPPORT"], tid, "REJECTED", note="   ")) == "NOTE_REQUIRED"
    r = api.transition(staff["ADMIN"], tid, "WAREHOUSE_PENDING")
    assert r.status_code == 200 and r.json()["status"] == "WAREHOUSE_PENDING"
    assert api.transition(staff["SUPPORT"], tid, "TO_BE_REFUNDED").status_code == 403
    assert api.transition(staff["SUPPORT"], tid, "REJECTED", note="x").status_code == 409
    assert api.transition(staff["WAREHOUSE"], tid, "TO_BE_REFUNDED").json()["status"] == "TO_BE_REFUNDED"
    assert api.transition(staff["ADMIN"], tid, "CLOSED").status_code == 409
    assert api.transition(customer["token"], tid, "REJECTED", note="x").status_code == 403
    assert api.transition(staff["SUPPORT"], 987654321, "WAREHOUSE_PENDING").status_code == 404


def test_concurrent_transition_exactly_one_wins(api, customer, staff):
    t = lodge(api, customer)
    with cf.ThreadPoolExecutor(8) as ex:
        rs = list(ex.map(lambda _: api.transition(staff["SUPPORT"], t["id"], "WAREHOUSE_PENDING"), range(8)))
    codes = sorted(r.status_code for r in rs)
    assert codes.count(200) == 1 and codes.count(409) == 7


# ------------------------------------------------------------------ courier rates
def test_rates_state_guard_sorting_and_payload(api, customer, staff, mock):
    t = lodge(api, customer, qty=2)
    r = api.req("GET", f"/api/staff/tickets/{t['id']}/courier-rates", staff["SUPPORT"])
    assert r.status_code == 409 and err_code(r) == "INVALID_STATE"
    advance_to_warehouse(api, staff, t)
    r = api.req("GET", f"/api/staff/tickets/{t['id']}/courier-rates", staff["SUPPORT"]).json()
    assert [x["courier"] for x in r["rates"]] == ["SHIPDELIGHT", "ITHINK"] and r["unavailable"] == []
    call = mock.calls("ithink.rates")[0]["body"]
    assert call == {"pickup_pincode": "110017", "delivery_pincode": "121001", "weight_grams": 1000}
    mock.config({"couriers": {"ithink": {"rate_paise": 5000}}})
    assert api.req("GET", f"/api/staff/tickets/{t['id']}/courier-rates", staff["SUPPORT"]).json()["rates"][0]["courier"] == "ITHINK"
    mock.config({"couriers": {"ithink": {"rate_paise": 7600, "eta_days": 2}}})  # tie on rate -> eta asc
    assert api.req("GET", f"/api/staff/tickets/{t['id']}/courier-rates", staff["SUPPORT"]).json()["rates"][0]["courier"] == "ITHINK"
    assert api.req("GET", "/api/staff/tickets/123456789/courier-rates", staff["SUPPORT"]).status_code == 404
    assert api.req("GET", f"/api/staff/tickets/{t['id']}/courier-rates", customer["token"]).status_code == 403


def test_rates_timeout_error_and_parallel(api, customer, staff, mock):
    t = to_warehouse(api, staff, customer)
    url = f"/api/staff/tickets/{t['id']}/courier-rates"
    mock.config({"couriers": {"ithink": {"mode": "slow"}}})
    t0 = time.time(); r = api.req("GET", url, staff["SUPPORT"]); dt_ = time.time() - t0
    assert dt_ < 3.0 and r.status_code == 200
    assert r.json()["unavailable"] == [{"courier": "ITHINK", "reason": "TIMEOUT"}] and len(r.json()["rates"]) == 1
    mock.config({"couriers": {"ithink": {"mode": "slow"}, "shipdelight": {"mode": "slow"}}})
    t0 = time.time(); r = api.req("GET", url, staff["SUPPORT"]); dt_ = time.time() - t0
    assert dt_ < 3.0 and r.json()["rates"] == [] and len(r.json()["unavailable"]) == 2  # parallel: ~2s, not ~4s
    mock.config({"couriers": {"ithink": {"mode": "ok"}, "shipdelight": {"mode": "error"}}})
    r = api.req("GET", url, staff["SUPPORT"]).json()
    assert r["unavailable"] == [{"courier": "SHIPDELIGHT", "reason": "ERROR"}] and r["rates"][0]["courier"] == "ITHINK"


# ------------------------------------------------------------------ refund
def refund(api, tok, tid, key=None):
    return api.req("POST", f"/api/staff/tickets/{tid}/refund", tok, headers={"Idempotency-Key": key} if key else {})


def test_refund_happy_path_and_idempotent_retry(api, customer, staff, mock):
    t = to_refund_state(api, staff, customer)
    assert refund(api, staff["WAREHOUSE"], t["id"], "k").status_code == 403
    assert err_code(refund(api, staff["ADMIN"], t["id"])) == "IDEMPOTENCY_KEY_REQUIRED"
    r1 = refund(api, staff["ADMIN"], t["id"], "key-1")
    assert r1.status_code == 200 and r1.json()["status"] == "CLOSED" and r1.json()["refund_id"].startswith("rfnd_")
    r2 = refund(api, staff["ADMIN"], t["id"], "key-1")
    assert r2.status_code == 200 and r2.json() == r1.json()
    calls = mock.calls("razorpay.refund")
    assert len(calls) == 1 and calls[0]["body"]["amount"] == 129900 and calls[0]["body"]["payment_id"] == customer["order"]["razorpay_payment_id"]
    assert calls[0]["body"]["notes"]["ticket_id"] == t["id"]
    r3 = refund(api, staff["ADMIN"], t["id"], "other-key")
    assert r3.status_code == 409 and err_code(r3) == "INVALID_STATE"
    assert len(mock.calls("razorpay.refund")) == 1


def test_refund_wrong_state(api, customer, staff, mock):
    t = to_warehouse(api, staff, customer)
    assert refund(api, staff["ADMIN"], t["id"], "k").status_code == 409
    assert refund(api, staff["ADMIN"], 424242424, "k").status_code == 404
    assert mock.calls("razorpay.refund") == []


def test_refund_two_admins_pay_once(api, customer, staff, mock):
    t = to_refund_state(api, staff, customer)
    with cf.ThreadPoolExecutor(6) as ex:
        rs = list(ex.map(lambda i: refund(api, staff["ADMIN"], t["id"], f"race-{i}"), range(6)))
    assert sorted(r.status_code for r in rs) == [200, 409, 409, 409, 409, 409]
    assert len(mock.calls("razorpay.refund")) == 1


def test_refund_same_key_concurrent_pays_once(api, customer, staff, mock):
    t = to_refund_state(api, staff, customer)
    with cf.ThreadPoolExecutor(4) as ex:
        rs = list(ex.map(lambda _: refund(api, staff["ADMIN"], t["id"], "same"), range(4)))
    assert all(r.status_code == 200 for r in rs) and len({r.json()["refund_id"] for r in rs}) == 1
    assert len(mock.calls("razorpay.refund")) == 1


def test_refund_failure_keeps_state_and_can_retry(api, customer, staff, mock):
    t = to_refund_state(api, staff, customer)
    mock.config({"razorpay": {"mode": "error"}})
    r = refund(api, staff["ADMIN"], t["id"], "retry-key")
    assert r.status_code == 502 and err_code(r) == "REFUND_FAILED"
    assert api.req("GET", f"/api/tickets/{t['id']}", staff["ADMIN"]).json()["status"] == "TO_BE_REFUNDED"
    mock.config({"razorpay": {"mode": "ok"}})
    r = refund(api, staff["ADMIN"], t["id"], "retry-key")  # even the same key may be retried after a failure
    assert r.status_code == 200 and r.json()["status"] == "CLOSED"


# ------------------------------------------------------------------ misc
def test_misc_error_shapes(api):
    r = api.c.get("/api/nope")
    assert r.status_code == 404 and r.json()["error"]["code"]
    assert api.c.post("/api/health").status_code == 405
