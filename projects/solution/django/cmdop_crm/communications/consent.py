"""May this address be answered now? Asked anew at every step of a reply, over every record of the organization that holds it.

A block belongs to the person, not to one record or to an address that is still in use: a retired address and a record
that was merged into another count as well. Only "do not contact" is asked; "do not follow up" does not stop an answer.
The rule itself is the database function `crm_address_state` (contacts 0012): the sender's role may ask it and reads nothing.
"""
from django.db import connections

from .registry import ALIAS

BLOCKED, REVIEW, CLEAR = "blocked", "review", "clear"


def address_state(*, tenant_id, address):
    """BLOCKED: somebody with this address asked not to be contacted. REVIEW: a sign of it waits for a person. CLEAR: neither."""
    from cmdop_crm.crm.apps.contacts.channels import normalize
    from cmdop_crm.crm.apps.contacts.models import ContactChannel

    try:
        _, lookup = normalize(ContactChannel.Kind.EMAIL, address)
    except ValueError:
        return BLOCKED  # An address the CRM cannot compare cannot be cleared either.
    with connections[ALIAS].cursor() as cursor:
        cursor.execute("SELECT crm_address_state(%s, %s)", [tenant_id, lookup])
        state = cursor.fetchone()[0]
    return state if state in (REVIEW, CLEAR) else BLOCKED
