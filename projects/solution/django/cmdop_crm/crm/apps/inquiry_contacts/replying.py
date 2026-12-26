"""Opening one polled conversation for a reply: the step between "Reply" and the first draft.

The mail list shows a conversation as the poller stored it. A reply hangs on something narrower: one exact message,
read live, whose sender is a person of this project and may be written to. This command makes that reply source:

1. one bounded live read under the production policy (`read_production_source`; only while the route may send),
2. its link to the person who holds the sender's address here, and the admission (`admit_reply_source`),
3. the source's record in the review host's directory, which every later save, review and confirmation reads.

The same unanswered message gives the same reply source, whoever asks and how often. A newer message gives another
one; drafts on the older one are refused as changed by the host's own re-read. Nothing is sent or written to the mailbox.
"""
from django.db import transaction
from pydantic import SecretStr

from cmdop_crm.conf import setting
from cmdop_crm.communications.consent import BLOCKED, CLEAR, address_state
from cmdop_crm.communications.delivery import AdapterBinding
from cmdop_crm.communications.drafts import has_send_intent
from cmdop_crm.communications.effect_admission import EffectUnavailable, require_effect_generation
from cmdop_crm.communications.intents import release_lapsed
from cmdop_crm.communications.models import MailGrant, ReplySource
from cmdop_crm.communications.nylas_health import read_key_file
from cmdop_crm.communications.nylas_source import ProductionThread, SourceUnavailable
from cmdop_crm.communications.production_mail import parse_physical_ref
from cmdop_crm.communications.production_source import NotOwed, SwitchOff, read_production_source
from cmdop_crm.communications.registry import ALIAS, MailUnavailable
from cmdop_crm.communications.review_host import register_production_source
from cmdop_crm.communications.review_host_config import ReviewHostConfig
from cmdop_crm.crm.apps.contacts.channels import normalize
from cmdop_crm.crm.apps.contacts.models import ContactChannel, ContactProject

from .admission import admit_reply_source
from .services import bind_inquiry_contact

READS = 4


class ReplyRefused(Exception):
    """No reply can be opened, with the reason a person can act on."""
    REASONS = ("off", "paused", "answered", "on_its_way", "not_in_people", "do_not_contact", "consent_unknown", "unavailable")

    def __init__(self, reason):
        assert reason in self.REASONS
        super().__init__(reason)
        self.reason = reason


def may_reply(*, user_id, scope):
    """Whether the page may offer an answer at all: the host may send, this mailbox may, and this person may on it. Every step asks again."""
    if type(setting("CRM_MAIL_REVIEW_HOST")) is not ReviewHostConfig or scope.provider != "nylas":
        return False
    return MailGrant.objects.using(ALIAS).filter(
        route_id=scope.route_id, route__enabled=True, route__send_enabled=True, read=True, prepare=True, review=True, send=True,
        receipt_read=True,  # else the page could send and never say what became of it
        access__membership__user_id=user_id, access__membership__enabled=True, access__project_id=scope.project_id).exists()


def _person(scope, address):
    """The binding of the person this address belongs to here, unless somebody with the address asked not to be contacted."""
    state = address_state(tenant_id=scope.tenant_id, address=address)
    if state != CLEAR:
        raise ReplyRefused("do_not_contact" if state == BLOCKED else "consent_unknown")
    try:
        _, lookup = normalize(ContactChannel.Kind.EMAIL, address)
    except ValueError:
        raise ReplyRefused("unavailable") from None
    channels = ContactChannel.objects.using(ALIAS).filter(
        tenant_id=scope.tenant_id, kind=ContactChannel.Kind.EMAIL, enabled=True, lookup=lookup)
    held = channels.filter(project_id=scope.project_id).order_by("created_at", "id").values_list("contact_id", flat=True)
    bindings = {b.contact_id: b for b in ContactProject.objects.using(ALIAS).filter(
        tenant_id=scope.tenant_id, project_id=scope.project_id, contact_id__in=list(held), enabled=True)}
    binding = next((bindings[c] for c in held if c in bindings), None)
    if binding is None:
        raise ReplyRefused("not_in_people")
    return binding


def open_reply(*, user_id, scope, host):
    """`scope`: the viewer's current `selected_thread_scope`. Returns the reply source's id or raises ReplyRefused."""
    if scope.provider != "nylas" or scope.observation != "complete":
        raise ReplyRefused("unavailable")
    try:
        region, grant_id = parse_physical_ref(scope.physical_ref)
        thread = ProductionThread(
            binding=AdapterBinding(scope.mailbox_id, scope.incarnation, scope.binding_generation, scope.provider,
                                   scope.physical_ref),
            tenant_id=scope.tenant_id, project_id=scope.project_id, route_id=scope.route_id, region=region,
            grant_id=grant_id, mailbox_email=scope.sender_address, thread_id=scope.occurrence_ref)
    except (MailUnavailable, SourceUnavailable, ValueError):
        raise ReplyRefused("unavailable") from None
    # Without the operator's assignment for exactly this mailbox nothing could be reviewed: do not even read.
    if not host.assigned(thread):
        raise ReplyRefused("off")
    # The stage owner may have closed the admission, or a restart of the host moved the lock: nothing could be confirmed.
    try:
        require_effect_generation()
    except EffectUnavailable:
        raise ReplyRefused("paused") from None
    try:
        key = read_key_file(str(host.config.key_file))
    except Exception:
        raise ReplyRefused("unavailable") from None
    left = [READS]

    async def reserve():
        left[0] -= 1
        return left[0] >= 0

    try:
        read = read_production_source(thread, user_id=user_id, key=key if isinstance(key, SecretStr) else SecretStr(key),
                                      transport_factory=host.transport_factory, reserve_read=reserve)
    except SwitchOff:
        raise ReplyRefused("off") from None
    except NotOwed:
        raise ReplyRefused("answered") from None
    except SourceUnavailable:
        raise ReplyRefused("unavailable") from None
    # One answer to one message. What was confirmed goes out by itself; what nobody took in time leaves the way open again.
    release_lapsed(source_id=read.source.source_id)
    if has_send_intent(read.source.source_id):
        raise ReplyRefused("on_its_way")
    # Asked each time: an admitted source says nothing about a block that came later.
    person = _person(scope, read.spec.peer_email)
    source_id = read.source.source_id
    try:
        with transaction.atomic(using=ALIAS):
            bind_inquiry_contact(
                tenant_id=scope.tenant_id, project_id=scope.project_id, source_id=source_id,
                expected_source_generation=read.source.generation, contact_binding_id=person.pk,
                expected_contact_id=person.contact_id)
            if not ReplySource.objects.using(ALIAS).filter(pk=source_id, generation=read.source.generation, eligible=True).exists():
                admit_reply_source(user_id=user_id, spec=read.spec, evidence=read.evidence,
                                   expected_generation=read.source.generation)
    except MailUnavailable:
        raise ReplyRefused("unavailable") from None
    # Last: a source without its record is refused by the host, and the next opening writes it.
    register_production_source(host.config, read, source_id=source_id)
    return source_id
