"""Customer OTP login and staff password login."""
import datetime as dt
import hmac
import logging
import secrets

from .config import settings
from .db import tx
from .errors import ApiError
from .security import burn_password_check, hash_otp, make_token, verify_password

log = logging.getLogger("returndesk")
TEST_OTP = "123456"
OTP_TTL = dt.timedelta(minutes=5)
OTP_RESEND_COOLDOWN = dt.timedelta(seconds=30)
MAX_OTP_ATTEMPTS = 5


def request_otp(phone: str) -> None:
    if settings.is_test:
        return  # APP_ENV=test: every OTP is 123456, nothing is stored and no SMS is sent
    now = dt.datetime.now(dt.timezone.utc)
    with tx() as conn:
        row = conn.execute("SELECT last_sent_at FROM otp_codes WHERE phone = %s FOR UPDATE", (phone,)).fetchone()
        if row and now - row["last_sent_at"] < OTP_RESEND_COOLDOWN:
            return  # resend cooldown: keep the existing code, still answer sent=true (no information leak)
        otp = f"{secrets.randbelow(1_000_000):06d}"
        conn.execute(
            "INSERT INTO otp_codes (phone, code_hash, expires_at, attempts, last_sent_at) VALUES (%s,%s,%s,0,%s) "
            "ON CONFLICT (phone) DO UPDATE SET code_hash=EXCLUDED.code_hash, expires_at=EXCLUDED.expires_at, attempts=0, last_sent_at=EXCLUDED.last_sent_at",
            (phone, hash_otp(phone, otp), now + OTP_TTL, now))
    # No SMS provider is wired in this assignment: the "SMS gateway" is the server log.
    log.info("SMS to %s: your KOTU ReturnDesk OTP is %s (valid 5 minutes)", phone, otp)


def verify_otp(phone: str, otp: str) -> str:
    if settings.is_test:
        ok = hmac.compare_digest(otp, TEST_OTP)
    else:
        now = dt.datetime.now(dt.timezone.utc)
        with tx() as conn:
            row = conn.execute("SELECT * FROM otp_codes WHERE phone = %s FOR UPDATE", (phone,)).fetchone()
            ok = False
            if row and row["expires_at"] > now and row["attempts"] < MAX_OTP_ATTEMPTS:
                ok = hmac.compare_digest(hash_otp(phone, otp), row["code_hash"])
                if ok:
                    conn.execute("DELETE FROM otp_codes WHERE phone = %s", (phone,))  # single use
                else:
                    conn.execute("UPDATE otp_codes SET attempts = attempts + 1 WHERE phone = %s", (phone,))
    if not ok:
        raise ApiError(401, "INVALID_OTP", "Incorrect or expired OTP")
    return make_token(sub=phone, role="CUSTOMER")


def staff_login(email: str, password: str) -> tuple[str, str]:
    with tx() as conn:
        row = conn.execute("SELECT id, password_hash, role, is_active FROM staff_users WHERE email = %s", (email.strip().lower(),)).fetchone()
    if not row:
        burn_password_check(password)
        raise ApiError(401, "INVALID_CREDENTIALS", "Wrong email or password")
    if not (verify_password(password, row["password_hash"]) and row["is_active"]):
        raise ApiError(401, "INVALID_CREDENTIALS", "Wrong email or password")
    return make_token(sub=str(row["id"]), role=row["role"]), row["role"]
