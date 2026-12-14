"""Seed data: the three staff users (always) and a few demo orders for the parent portal (optional)."""
import datetime as dt
import logging

from .config import settings
from .db import tx
from .security import hash_password

log = logging.getLogger("returndesk")

STAFF = [
    ("support@kotu.test", "Support@123", "SUPPORT"),
    ("warehouse@kotu.test", "Warehouse@123", "WAREHOUSE"),
    ("admin@kotu.test", "Admin@123", "ADMIN"),
]

DEMO_PHONE = "+919000000001"


def seed_staff() -> None:
    with tx() as conn:
        for email, password, role in STAFF:
            exists = conn.execute("SELECT 1 FROM staff_users WHERE email = %s", (email,)).fetchone()
            if not exists:
                conn.execute("INSERT INTO staff_users (email, password_hash, role) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                             (email, hash_password(password), role))


def seed_demo() -> None:
    """Demo orders for phone 9000000001 so the portal has something to show on a fresh clone."""
    now = dt.datetime.now(dt.timezone.utc)
    orders = [
        (910000000001, "#KOTU-DEMO-1", 3, "HR", "Faridabad", "121002", [
            (910000000011, "SNS-SHIRT-WHT-32", "SNS Shirt White - 32", "SHIRT", 2, 129900, 0),
            (910000000012, "SNS-BELT-BLK-M", "SNS Belt Black - M", "BELT", 1, 49900, 0)]),
        (910000000002, "#KOTU-DEMO-2", 6, "DL", "New Delhi", "110017", [
            (910000000021, "SNS-BLAZER-NVY-38", "SNS Blazer Navy - 38", "BLAZER", 1, 349900, 50000),
            (910000000022, "SNS-TROUSER-GRY-28", "SNS Trouser Grey - 28", "TROUSER", 2, 149900, 15000)]),
        (910000000003, "#KOTU-DEMO-3", 30, "KA", "Bengaluru", "560001", [
            (910000000031, "SNS-SHIRT-WHT-30", "SNS Shirt White - 30", "SHIRT", 1, 129900, 0)]),
        (910000000004, "#KOTU-DEMO-4", None, "MH", "Mumbai", "400001", [
            (910000000041, "SNS-TROUSER-GRY-26", "SNS Trouser Grey - 26", "TROUSER", 1, 149900, 0)]),
    ]
    with tx() as conn:
        for oid, name, days, prov, city, zip_, lines in orders:
            if conn.execute("SELECT 1 FROM orders WHERE id = %s", (oid,)).fetchone():
                continue
            delivered = None if days is None else now - dt.timedelta(days=days)
            conn.execute(
                "INSERT INTO orders (id, name, phone, email, created_at, delivered_at, razorpay_payment_id, province_code, city, zip) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (oid, name, DEMO_PHONE, "demo.parent@example.com", now - dt.timedelta(days=(days or 0) + 4), delivered,
                 f"pay_demo{oid}", prov, city, zip_))
            for pos, (lid, sku, title, ptype, qty, price, disc) in enumerate(lines):
                conn.execute(
                    "INSERT INTO order_lines (order_id, line_item_id, position, sku, title, product_type, quantity, price_paise, total_discount_paise) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", (oid, lid, pos, sku, title, ptype, qty, price, disc))


def run_seed() -> None:
    seed_staff()
    if settings.seed_demo_data:
        seed_demo()
