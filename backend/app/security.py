"""Password hashing, bearer tokens and webhook signature checks (stdlib + PyJWT)."""
import base64
import hashlib
import hmac
import os
import time

import jwt

from .config import settings

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 14, 8, 1


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${h.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, h = stored.split("$")
        calc = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(calc.hex(), h)
    except Exception:
        return False


_DUMMY_HASH = hash_password("dummy-password-for-timing")


def burn_password_check(password: str) -> None:
    """Equalise login timing for unknown emails."""
    verify_password(password, _DUMMY_HASH)


def make_token(*, sub: str, role: str, ttl_seconds: int | None = None) -> str:
    now = int(time.time())
    return jwt.encode({"sub": sub, "role": role, "iat": now, "exp": now + (ttl_seconds or settings.token_ttl_seconds)},
                      settings.jwt_secret, algorithm="HS256")


def decode_token(token: str) -> dict | None:
    try:
        claims = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"], options={"require": ["exp", "sub", "role"]})
    except Exception:
        return None
    if not isinstance(claims.get("sub"), str) or not isinstance(claims.get("role"), str):
        return None
    return claims


def verify_shopify_hmac(raw_body: bytes, header_value: str | None) -> bool:
    """HMAC-SHA256 over the RAW body, base64 encoded, constant-time compare."""
    if not header_value:
        return False
    expected = base64.b64encode(hmac.new(settings.shopify_webhook_secret.encode(), raw_body, hashlib.sha256).digest())
    return hmac.compare_digest(expected, header_value.strip().encode())


def hash_otp(phone: str, otp: str) -> str:
    return hmac.new(settings.jwt_secret.encode(), f"{phone}:{otp}".encode(), hashlib.sha256).hexdigest()
