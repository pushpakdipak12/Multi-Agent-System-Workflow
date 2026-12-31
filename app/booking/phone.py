import re


def normalize_phone(raw: str) -> str:
    """Turn '98xxxxxxxx', '098xxxxxxxx', '+91 98xxx xxxxx' or '9198xxxxxxxx' into '+9198xxxxxxxx'."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 10:
        digits = "91" + digits
    elif len(digits) == 11 and digits.startswith("0"):
        digits = "91" + digits[1:]
    if not (len(digits) == 12 and digits.startswith("91") and digits[2] in "6789"):
        raise ValueError(f"not an Indian mobile number: {raw!r}")
    return "+" + digits


def mask_phone(phone: str) -> str:
    """'+919000000123' -> '+91******0123' for logs."""
    return phone[:3] + "*" * (len(phone) - 7) + phone[-4:] if len(phone) > 7 else "****"
