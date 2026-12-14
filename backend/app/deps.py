"""Request helpers: JSON body parsing and bearer-token authentication / role checks."""
import json
from dataclasses import dataclass

from fastapi import Request

from .db import tx
from .errors import ApiError
from .security import decode_token

MAX_BIGINT = 9_223_372_036_854_775_807


@dataclass
class Principal:
    kind: str            # "CUSTOMER" | "STAFF"
    role: str            # CUSTOMER | SUPPORT | WAREHOUSE | ADMIN
    phone: str | None = None
    staff_id: int | None = None
    email: str | None = None

    @property
    def actor(self) -> str:
        return f"staff:{self.email}" if self.kind == "STAFF" else f"customer:{self.phone}"


def _has_nul(value) -> bool:
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, list):
        return any(_has_nul(v) for v in value)
    if isinstance(value, dict):
        return any(_has_nul(k) or _has_nul(v) for k, v in value.items())
    return False


def parse_json_bytes(raw: bytes):
    """Parse JSON; any failure is a 400 INVALID_PAYLOAD (never a 500)."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise ApiError(400, "INVALID_PAYLOAD", "Request body is not valid JSON")
    if _has_nul(data):
        raise ApiError(400, "INVALID_PAYLOAD", "Request body contains invalid characters")
    return data


async def json_object(request: Request) -> dict:
    """Body must be valid JSON (else 400) and a JSON object (else 422)."""
    data = parse_json_bytes(await request.body())
    if not isinstance(data, dict):
        raise ApiError(422, "VALIDATION_ERROR", "Request body must be a JSON object")
    return data


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    parts = header.split(" ")
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
        raise ApiError(401, "UNAUTHENTICATED", "Missing or malformed bearer token")
    return parts[1]


def authenticate(request: Request) -> Principal:
    claims = decode_token(_bearer(request))
    if claims is None:
        raise ApiError(401, "UNAUTHENTICATED", "Invalid or expired token")
    role = claims["role"]
    if role == "CUSTOMER":
        return Principal(kind="CUSTOMER", role="CUSTOMER", phone=claims["sub"])
    if role in ("SUPPORT", "WAREHOUSE", "ADMIN"):
        try:
            staff_id = int(claims["sub"])
        except ValueError:
            raise ApiError(401, "UNAUTHENTICATED", "Invalid token")
        with tx() as conn:  # role is re-read from the DB so a demoted/disabled user loses access immediately
            row = conn.execute("SELECT id, email, role, is_active FROM staff_users WHERE id = %s", (staff_id,)).fetchone()
        if not row or not row["is_active"] or row["role"] != role:
            raise ApiError(401, "UNAUTHENTICATED", "Invalid token")
        return Principal(kind="STAFF", role=row["role"], staff_id=row["id"], email=row["email"])
    raise ApiError(401, "UNAUTHENTICATED", "Invalid token")


def customer_only(request: Request) -> Principal:
    p = authenticate(request)
    if p.kind != "CUSTOMER":
        raise ApiError(403, "FORBIDDEN", "Customers only")
    return p


def any_user(request: Request) -> Principal:
    return authenticate(request)


def staff_any(request: Request) -> Principal:
    p = authenticate(request)
    if p.kind != "STAFF":
        raise ApiError(403, "FORBIDDEN", "Staff only")
    return p


def admin_only(request: Request) -> Principal:
    p = staff_any(request)
    if p.role != "ADMIN":
        raise ApiError(403, "FORBIDDEN", "Admins only")
    return p


def idempotency_key(request: Request) -> str:
    key = (request.headers.get("idempotency-key") or "").strip()
    if not key or len(key) > 200:
        raise ApiError(400, "IDEMPOTENCY_KEY_REQUIRED", "Idempotency-Key header is required")
    return key


def parse_id(value: str) -> int | None:
    """Path ids: positive int within bigint range, else None (-> caller returns 404)."""
    if not value.isascii() or not value.isdigit():
        return None
    n = int(value)
    return n if 0 < n <= MAX_BIGINT else None
