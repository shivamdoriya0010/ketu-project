"""Indian mobile number normalisation to E.164 (+91XXXXXXXXXX)."""
import re

_ALLOWED = re.compile(r"^\+?[0-9 \-().]+$")


def normalize_phone(raw) -> str | None:
    """Return '+91XXXXXXXXXX' or None when `raw` is not a valid Indian mobile number."""
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s or len(s) > 25 or not _ALLOWED.match(s) or "+" in s[1:]:
        return None
    has_plus = s.startswith("+")
    d = re.sub(r"\D", "", s)
    if has_plus:
        if not (d.startswith("91") and len(d) == 12):
            return None
        d = d[2:]
    elif len(d) == 10:
        pass
    elif len(d) == 11 and d.startswith("0"):
        d = d[1:]
    elif len(d) == 12 and d.startswith("91"):
        d = d[2:]
    elif len(d) == 14 and d.startswith("0091"):
        d = d[4:]
    else:
        return None
    if len(d) != 10 or d[0] not in "6789":
        return None
    return "+91" + d
