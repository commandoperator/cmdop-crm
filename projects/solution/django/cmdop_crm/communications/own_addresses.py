"""The addresses one mailbox writes from and receives for: its account and its aliases, each with the name people see.

An alias is one address, `info@one.example`, or a whole domain that delivers every name here, `@one.example`. A domain
covers itself only: `robot@mail.one.example` is not ours by it, a machine of ours that passes on inquiries stays a sender.
"""
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

MOST = 50


def key(address) -> str:
    return (address or "").strip().lower()


def clean_aliases(aliases) -> dict[str, str]:
    """`{"info@one.example": "One", "@two.example": "Two"}` as it is kept: lower case, short printable names. Anything else is refused."""
    if type(aliases) is not dict or len(aliases) > MOST:
        raise ValueError("Aliases are a list of at most 50 addresses with a name each.")
    kept = {}
    for address, name in aliases.items():
        if type(address) is not str or type(name) is not str or not name.strip() or len(name) > 40 or not name.isprintable():
            raise ValueError("Every alias needs an address and a short name.")
        try:
            validate_email(f"any{key(address)}" if key(address).startswith("@") else key(address))
        except ValidationError:
            raise ValueError("An alias is not an address.") from None
        if key(address) in kept:
            raise ValueError("An alias stands twice.")
        kept[key(address)] = name.strip()
    return kept


def alias_name(address, aliases) -> str:
    """The name an address of ours goes by; the exact address before its domain. Empty when it is no alias."""
    address, aliases = key(address), aliases or {}
    _, at, domain = address.rpartition("@")
    return (aliases.get(address) or aliases.get(at + domain, "")) if at and domain else ""


def is_own(address, account, aliases) -> bool:
    """Whether a letter from `address` is ours. Case never matters; an empty address is nobody's."""
    address = key(address)
    return bool(address) and (address == key(account) or bool(alias_name(address, aliases)))


def arrived_at(recipients, aliases) -> str:
    """The address of an alias a letter was written to, the first one named; empty for the account itself."""
    return next((key(address) for address in recipients if alias_name(address, aliases)), "")
