"""All configuration comes from environment variables (see .env.example)."""
import logging
import os
import secrets

log = logging.getLogger("returndesk")


def _env(name: str, default: str | None = None) -> str:
    v = os.environ.get(name)
    return v if v not in (None, "") else (default if default is not None else "")


class Settings:
    def __init__(self) -> None:
        self.app_env = _env("APP_ENV", "development")
        self.database_url = _env("DATABASE_URL", "postgresql://returndesk:returndesk@localhost:5432/returndesk")
        self.shopify_webhook_secret = _env("SHOPIFY_WEBHOOK_SECRET", "kotu_test_secret")
        self.courier_ithink_url = _env("COURIER_ITHINK_URL", "http://localhost:9100/ithink").rstrip("/")
        self.courier_shipdelight_url = _env("COURIER_SHIPDELIGHT_URL", "http://localhost:9100/shipdelight").rstrip("/")
        self.razorpay_api_url = _env("RAZORPAY_API_URL", "http://localhost:9100/razorpay").rstrip("/")
        self.razorpay_key_id = _env("RAZORPAY_KEY_ID", "")
        self.razorpay_key_secret = _env("RAZORPAY_KEY_SECRET", "")
        secret = _env("JWT_SECRET")
        if not secret:
            secret = secrets.token_urlsafe(48)
            log.warning("JWT_SECRET not set: using a random per-process secret (tokens die on restart)")
        self.jwt_secret = secret
        self.token_ttl_seconds = int(_env("TOKEN_TTL_SECONDS", "43200"))
        self.cors_origins = [o.strip() for o in _env("CORS_ORIGINS", "http://localhost:3000").split(",") if o.strip()]
        self.seed_demo_data = _env("SEED_DEMO_DATA", "true").lower() in ("1", "true", "yes")
        self.courier_timeout_seconds = float(_env("COURIER_TIMEOUT_SECONDS", "2"))
        self.pickup_pincode_fallback = _env("PICKUP_PINCODE_FALLBACK", "121001")
        self.delivery_pincode = _env("WAREHOUSE_PINCODE", "121001")

    @property
    def is_test(self) -> bool:
        return self.app_env.lower() == "test"


settings = Settings()
