"""Courier rate comparison: both couriers in parallel, hard 2 s deadline each, partial failure tolerated."""
import asyncio
import logging

import httpx

from .config import settings

log = logging.getLogger("returndesk")


async def _quote(client: httpx.AsyncClient, name: str, base_url: str, payload: dict):
    """Returns ('ok', rate) or ('fail', reason)."""
    try:
        async with asyncio.timeout(settings.courier_timeout_seconds):  # wall-clock cap, not just per-read
            r = await client.post(f"{base_url}/rates", json=payload)
    except (TimeoutError, httpx.TimeoutException):
        return name, "fail", "TIMEOUT"
    except Exception as exc:
        log.warning("courier %s failed: %s", name, exc)
        return name, "fail", "ERROR"
    try:
        if r.status_code // 100 != 2:
            return name, "fail", "ERROR"
        d = r.json()
        rate, eta = d["rate_paise"], d["eta_days"]
        if isinstance(rate, bool) or not isinstance(rate, int) or rate < 0 or isinstance(eta, bool) or not isinstance(eta, int):
            return name, "fail", "ERROR"
        return name, "ok", {"courier": name, "rate_paise": rate, "eta_days": eta}
    except Exception:
        return name, "fail", "ERROR"


async def fetch_rates(pickup_pincode: str, total_units: int) -> dict:
    payload = {"pickup_pincode": pickup_pincode, "delivery_pincode": settings.delivery_pincode,
               "weight_grams": 500 * total_units}
    timeout = httpx.Timeout(settings.courier_timeout_seconds)
    async with httpx.AsyncClient(timeout=timeout) as client:
        results = await asyncio.gather(
            _quote(client, "ITHINK", settings.courier_ithink_url, payload),
            _quote(client, "SHIPDELIGHT", settings.courier_shipdelight_url, payload))
    rates = sorted((v for _, s, v in results if s == "ok"), key=lambda r: (r["rate_paise"], r["eta_days"]))
    unavailable = [{"courier": n, "reason": v} for n, s, v in results if s == "fail"]
    return {"rates": rates, "unavailable": unavailable}
