"""Directory channel rules shared by the native writer and offline checks."""
import re

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

KINDS = ("email", "phone")
PER_KIND_LIMIT = 20
PHONE_CHARACTERS = re.compile(r"[0-9+()\-. ]+")


def normalize(kind, value):
    """Return (value, lookup). The value keeps its spelling; the lookup is a comparison form or None."""
    if kind not in KINDS:
        raise ValueError("Unsupported channel.")
    if type(value) is not str:
        raise ValueError("A channel value is required.")
    value = value.strip()
    if not value or len(value) > 320:
        raise ValueError("A channel value is required.")
    if kind == "email":
        try:
            validate_email(value)
        except ValidationError:
            raise ValueError("Not a valid email address.") from None
        local, _, domain = value.rpartition("@")
        return value, f"{local}@{domain.lower()}"
    if (len(value) > 64 or not PHONE_CHARACTERS.fullmatch(value) or not re.search(r"[0-9]", value)
            or "+" in value[1:]):
        raise ValueError("Not a phone number.")
    digits = re.sub(r"[^0-9]", "", value)
    explicit = value.startswith("+") and 8 <= len(digits) <= 15 and digits[0] != "0"
    return value, f"+{digits}" if explicit else None
