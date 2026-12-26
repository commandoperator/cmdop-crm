"""Rooms and seats. A room belongs to one organization and one project; its slug is the shareable link, never the
LiveKit room name: random, no personal data. A seat is staff (a user), a known client (a contact, personal link) or a
guest who gave a name and e-mail (general link)."""
import secrets
from uuid import UUID, uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q

MEDIA_PREFIX = "crm-"
SLUG_ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"


def new_slug() -> str:
    """12 characters from a 32-letter alphabet (60 bits): not guessable; the miss throttle is a second fence."""
    return "".join(secrets.choice(SLUG_ALPHABET) for _ in range(12))


class Room(models.Model):
    class State(models.TextChoices):
        OPEN = "open"
        CLOSED = "closed"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    tenant = models.ForeignKey("crm_access.Tenant", on_delete=models.PROTECT)
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    slug = models.CharField(max_length=32, unique=True, default=new_slug, editable=False)
    title = models.CharField(max_length=200, blank=True)
    state = models.CharField(max_length=8, choices=State.choices, default=State.OPEN)
    # Recorded by default, audio only, no consent step and no notice.
    recorded = models.BooleanField(default=True)
    link_enabled = models.BooleanField(default=True)
    # A personal room: its link seats this contact, once, until it expires.
    contact = models.ForeignKey("crm_contacts.Contact", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    personal_expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(contact__isnull=True, personal_expires_at__isnull=True)
                                   | Q(contact__isnull=False, personal_expires_at__isnull=False),
                                   name="crm_calls_room_personal_pair"),
            models.CheckConstraint(condition=Q(state="open", closed_at__isnull=True)
                                   | Q(state="closed", closed_at__isnull=False), name="crm_calls_room_closed_at"),
        ]
        indexes = [models.Index(fields=["tenant", "project", "-created_at"], name="crm_calls_room_project")]

    @property
    def media_name(self) -> str:
        """What the media server calls this room. Never the slug: that opens the call, and the server writes names into its logs and events."""
        return f"{MEDIA_PREFIX}{self.pk}"

    @classmethod
    def pk_of(cls, media_name):
        """The room's key in such a name, or None for a room that is not ours."""
        if type(media_name) is not str or not media_name.startswith(MEDIA_PREFIX):
            return None
        try:
            pk = UUID(media_name.removeprefix(MEDIA_PREFIX))
        except ValueError:
            return None
        return pk if media_name == f"{MEDIA_PREFIX}{pk}" else None


class Seat(models.Model):
    class Role(models.TextChoices):
        HOST = "host"
        GUEST = "guest"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="seats")
    # What LiveKit sees (token `sub`, egress file names): opaque, never a name or an e-mail.
    identity = models.CharField(max_length=40, default="", editable=False)
    role = models.CharField(max_length=8, choices=Role.choices)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    contact = models.ForeignKey("crm_contacts.Contact", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    guest_name = models.CharField(max_length=80, blank=True)
    guest_email = models.CharField(max_length=254, blank=True)
    guest_phone = models.CharField(max_length=32, blank=True)
    # SHA-256 of the device claim the join answer handed out: the same device comes back to the same seat.
    claim_sha256 = models.CharField(max_length=64, blank=True)
    # Who tied a guest seat to a person and when. Null for a personal seat (the link named the person) and for an
    # unlinked guest. Only a seat linked here can be unlinked.
    linked_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="+")
    linked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    joined_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.UniqueConstraint(fields=("room", "identity"), name="crm_calls_seat_identity"),
            models.UniqueConstraint(fields=("room", "user"), condition=Q(user__isnull=False),
                                    name="crm_calls_seat_user"),
            models.UniqueConstraint(fields=("room",), condition=Q(contact__isnull=False),
                                    name="crm_calls_seat_one_contact"),
            models.CheckConstraint(condition=Q(role="host", user__isnull=False, contact__isnull=True)
                                   | Q(role="guest", user__isnull=True), name="crm_calls_seat_role"),
            models.CheckConstraint(condition=Q(user__isnull=False) | Q(contact__isnull=False) | ~Q(guest_name=""),
                                   name="crm_calls_seat_who"),
            models.CheckConstraint(condition=Q(linked_by__isnull=True, linked_at__isnull=True)
                                   | Q(linked_by__isnull=False, linked_at__isnull=False, contact__isnull=False),
                                   name="crm_calls_seat_linked"),
        ]

    @property
    def display_name(self) -> str:
        """The speaker's name follows the link: the person's name once the seat is tied to one."""
        if self.contact_id is not None:
            return self.contact.name[:80]
        return self.guest_name or "Host"

    def save(self, *args, **kwargs):
        if not self.identity:
            self.identity = "s" + uuid4().hex
        super().save(*args, **kwargs)


class Call(models.Model):
    """One stretch during which the room was live in LiveKit. A room can hold several (people left and came back)."""

    class State(models.TextChoices):
        LIVE = "live"
        ENDED = "ended"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    # PROTECT: a room with a recorded call is closed, never deleted underneath it.
    room = models.ForeignKey(Room, on_delete=models.PROTECT, related_name="calls")
    state = models.CharField(max_length=8, choices=State.choices, default=State.LIVE)
    livekit_room_sid = models.CharField(max_length=64, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    # The first egress failure, by LiveKit's status word only (its free text may carry paths).
    error = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["-started_at"]
        constraints = [
            # Two racing `room_started`/`track_published` events open one call, not two.
            models.UniqueConstraint(fields=("room",), condition=Q(state="live"), name="crm_calls_call_one_live"),
            models.CheckConstraint(condition=Q(state="live", ended_at__isnull=True)
                                   | Q(state="ended", ended_at__isnull=False), name="crm_calls_call_ended_at"),
        ]


class CallTrack(models.Model):
    """One published track of a call and the audio file its egress wrote. Video is listed, never recorded."""

    class File(models.TextChoices):
        PENDING = "pending"
        STORED = "stored"
        FAILED = "failed"
        NONE = "none"        # not recorded: video, or the room was not recorded, or no spool here

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    call = models.ForeignKey(Call, on_delete=models.CASCADE, related_name="tracks")
    # CASCADE: a guest seat erased by retention takes its recordings with it.
    seat = models.ForeignKey(Seat, null=True, blank=True, on_delete=models.CASCADE, related_name="tracks")
    identity = models.CharField(max_length=40, blank=True)
    livekit_track_id = models.CharField(max_length=64)
    kind = models.CharField(max_length=8, blank=True)
    source = models.CharField(max_length=24, blank=True)
    published_at = models.DateTimeField(auto_now_add=True)
    egress_id = models.CharField(max_length=64, blank=True)
    file_state = models.CharField(max_length=8, choices=File.choices, default=File.PENDING)
    file_path = models.CharField(max_length=300, blank=True)
    file_size = models.BigIntegerField(null=True, blank=True)
    error = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["published_at"]
        constraints = [
            models.UniqueConstraint(fields=("call", "livekit_track_id"), name="crm_calls_track_unique"),
        ]
        indexes = [models.Index(fields=["egress_id"], name="crm_calls_track_egress")]


class WebhookEvent(models.Model):
    """Every applied LiveKit webhook, by its event id: a replay is answered without being applied twice."""

    event_id = models.CharField(max_length=64, primary_key=True)
    name = models.CharField(max_length=32)
    outcome = models.CharField(max_length=8)
    received_at = models.DateTimeField(auto_now_add=True)
