"""Calls HTTP. Staff routes sit under the organization and project; the public join sits under `calls/join/`.

Staff: JWT, `calls_use` in that project, private no-store answers. Public join: no account, a strict JSON body, one
refusal for everything (`403 Join unavailable.`), 429 when an address spends its budget. Turnstile is checked here for a
general link; a personal link needs none. Not mounted in production until the owner switches calls on.
"""
from __future__ import annotations

import io
import json
import logging
from typing import ClassVar

import httpx
import jwt
from django.db import transaction
from django.utils.cache import patch_vary_headers
from django_cfg.middleware.authentication import JWTAuthenticationWithLastLogin
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, Throttled, ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.access.services import AccessUnavailable

from . import conf, livekit, people, reads, services, webhooks
from .tokens import NotConfigured, verify_webhook
from .throttle import RateLimited

TURNSTILE = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
WEBHOOK_LIMIT = 64 * 1024
log = logging.getLogger(__name__)


class _BoundedJSON(JSONParser):
    limit = 4096

    def parse(self, stream, media_type=None, parser_context=None):
        body = stream.read(self.limit + 1) if stream is not None else b""
        if len(body) > self.limit:
            raise ValidationError("Request too large.")
        return super().parse(io.BytesIO(body), media_type, parser_context)


class _Strict(serializers.Serializer):
    def to_internal_value(self, data):
        if not hasattr(data, "keys") or set(data.keys()) - set(self.fields):
            raise ValidationError("Unexpected field.")
        return super().to_internal_value(data)


class RoomCreateSerializer(_Strict):
    title = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    contactId = serializers.UUIDField(required=False, allow_null=True, default=None)
    recorded = serializers.BooleanField(required=False, default=True)


class JoinSerializer(_Strict):
    claim = serializers.CharField(max_length=64, required=False, allow_null=True, default=None)
    name = serializers.CharField(max_length=80, required=False, allow_null=True, default=None, trim_whitespace=False)
    email = serializers.CharField(max_length=254, required=False, allow_null=True, default=None)
    phone = serializers.CharField(max_length=32, required=False, allow_null=True, allow_blank=True, default=None)
    challenge = serializers.CharField(max_length=4096, required=False, allow_null=True, default=None)


def _grant_body(grant: services.JoinGrant) -> dict:
    body = {"state": grant.state}
    if grant.state == "joined":
        body.update(token=grant.token, serverUrl=grant.server_url, identity=grant.identity)
        if grant.claim:
            body["claim"] = grant.claim
    return body


class _Conflict(PermissionDenied):
    status_code = 409

    def __init__(self, detail, suggestions=()):
        super().__init__(detail)
        self.suggestions = suggestions


def _suggestions(rows):
    return [{"contactId": str(contact_id), "name": name} for contact_id, name in rows]


def _seat_body(view: people.SeatView) -> dict:
    return {"seatId": str(view.id), "role": view.role, "kind": view.kind, "name": view.name, "email": view.email,
            "phone": view.phone, "contactId": str(view.contact_id) if view.contact_id else None,
            "suggestions": _suggestions(view.suggestions),
            "joinedAt": view.joined_at.isoformat() if view.joined_at else None}


class _Private(APIView):
    renderer_classes: ClassVar[list[type]] = [JSONRenderer]
    parser_classes: ClassVar[list[type]] = [_BoundedJSON]

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        patch_vary_headers(response, ("Authorization",))
        return response


class _StaffView(_Private):
    authentication_classes: ClassVar[list[type]] = [JWTAuthenticationWithLastLogin]
    permission_classes: ClassVar[list[type]] = [IsAuthenticated]

    def handle_exception(self, exc):
        if isinstance(exc, _Conflict):
            body = {"detail": str(exc.detail)}
            if exc.suggestions:
                body["suggestions"] = _suggestions(exc.suggestions)
            return Response(body, status=409)
        return super().handle_exception(exc)

    def run(self, request, action, **scope):
        if request.query_params:
            raise ValidationError("Unexpected query parameter.")
        try:
            return action(actor_id=request.user.pk, **scope)
        except (AccessUnavailable, services.CallsUnavailable):
            raise PermissionDenied("Calls unavailable.") from None
        except services.ContactRestricted:
            raise _Conflict("This person is marked do not contact.") from None
        except people.SeatTaken:
            raise _Conflict("This person already has a seat in this call.") from None
        except people.AddressHeld as held:
            raise _Conflict("This address is already on a person here; link that person instead.",
                            suggestions=held.suggestions) from None


class CallAccessView(_StaffView):
    def get(self, request, tenant_id, project_id):
        access = self.run(request, services.call_access, tenant_id=tenant_id, project_id=project_id)
        return Response({"available": access["available"], "canUse": access["can_use"]})


class RoomCollectionView(_StaffView):
    def post(self, request, tenant_id, project_id):
        data = RoomCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        room = self.run(request, services.create_room, tenant_id=tenant_id, project_id=project_id,
                        title=data.validated_data["title"], contact_id=data.validated_data["contactId"],
                        recorded=data.validated_data["recorded"])
        meet = conf.current().meet_url
        return Response({"roomId": str(room.id), "slug": room.slug, "joinUrl": f"{meet}/j/{room.slug}",
                         "personal": room.contact_id is not None,
                         "personalExpiresAt": room.personal_expires_at.isoformat() if room.personal_expires_at else None,
                         "recorded": room.recorded}, status=201)


class RoomEnterView(_StaffView):
    def post(self, request, tenant_id, project_id, room_id):
        if request.data:
            raise ValidationError("No body expected.")
        name = (request.user.get_full_name() or "").strip() or "Host"
        grant = self.run(request, services.enter, tenant_id=tenant_id, project_id=project_id, room_id=room_id,
                         name=name)
        return Response(_grant_body(grant))


class RoomReleaseSeatView(_StaffView):
    def post(self, request, tenant_id, project_id, room_id):
        released = self.run(request, services.release_personal_seat, tenant_id=tenant_id, project_id=project_id,
                            room_id=room_id)
        return Response({"released": released})


class RoomCloseView(_StaffView):
    def post(self, request, tenant_id, project_id, room_id):
        closed = self.run(request, services.close, tenant_id=tenant_id, project_id=project_id, room_id=room_id)
        return Response({"closed": closed})


def verify_challenge(token: str | None, address: str) -> bool:
    """Cloudflare Turnstile siteverify with this deployment's secret; any doubt is a failure."""
    secret = conf.current().turnstile_secret
    if not secret or not token:
        return False
    try:
        answer = httpx.post(TURNSTILE, data={"secret": secret, "response": token, "remoteip": address},
                            timeout=5.0).json()
    except (httpx.HTTPError, ValueError):
        return False
    return answer.get("success") is True


class JoinView(_Private):
    authentication_classes: ClassVar[list[type]] = []
    permission_classes: ClassVar[list[type]] = [AllowAny]

    @transaction.non_atomic_requests
    def dispatch(self, *args, **kwargs):
        return super().dispatch(*args, **kwargs)

    def post(self, request, slug):
        if request.query_params:
            raise PermissionDenied("Join unavailable.")
        try:
            payload = request.data
        except Exception:  # an oversized or malformed body is one more refusal, said the same way
            raise PermissionDenied("Join unavailable.") from None
        form = JoinSerializer(data=payload)
        if not form.is_valid():
            raise PermissionDenied("Join unavailable.")
        values = form.validated_data
        address = request.META.get("REMOTE_ADDR") or "unknown"
        passed = values["challenge"] is not None and verify_challenge(values["challenge"], address)
        try:
            grant = services.join(slug=slug, address=address, claim=values["claim"], name=values["name"],
                                  email=values["email"], phone=values["phone"], challenge_passed=passed)
        except RateLimited:
            raise Throttled() from None
        except services.JoinRefused:
            raise PermissionDenied("Join unavailable.") from None
        return Response(_grant_body(grant))


class _CommandSerializer(_Strict):
    commandId = serializers.UUIDField()


class _LinkSerializer(_Strict):
    contactId = serializers.UUIDField()


class RoomSeatsView(_StaffView):
    def get(self, request, tenant_id, project_id, room_id):
        seats = self.run(request, people.read_seats, tenant_id=tenant_id, project_id=project_id, room_id=room_id)
        return Response({"seats": [_seat_body(seat) for seat in seats]})


class SeatLinkView(_StaffView):
    def post(self, request, tenant_id, project_id, room_id, seat_id):
        data = _LinkSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        seat = self.run(request, people.link_seat, tenant_id=tenant_id, project_id=project_id, room_id=room_id,
                        seat_id=seat_id, contact_id=data.validated_data["contactId"])
        return Response(_seat_body(seat))


class SeatUnlinkView(_StaffView):
    def post(self, request, tenant_id, project_id, room_id, seat_id):
        if request.data:
            raise ValidationError("No body expected.")
        seat = self.run(request, people.unlink_seat, tenant_id=tenant_id, project_id=project_id, room_id=room_id,
                        seat_id=seat_id)
        return Response(_seat_body(seat))


class SeatAddToPeopleView(_StaffView):
    def post(self, request, tenant_id, project_id, room_id, seat_id):
        data = _CommandSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        seat = self.run(request, people.add_seat_to_people, tenant_id=tenant_id, project_id=project_id,
                        room_id=room_id, seat_id=seat_id, command_id=data.validated_data["commandId"])
        return Response(_seat_body(seat))


class PersonCallsView(_StaffView):
    def get(self, request, tenant_id, project_id, contact_id):
        calls = self.run(request, people.person_calls, tenant_id=tenant_id, project_id=project_id,
                         contact_id=contact_id)
        return Response({"calls": [{"roomId": str(c.room_id), "title": c.title, "state": c.state,
                                    "createdAt": c.created_at.isoformat(), "seatId": str(c.seat_id)} for c in calls]})


def _row(row: reads.CallRow) -> dict:
    return {"roomId": str(row.id), "title": row.title, "state": row.state, "recorded": row.recorded,
            "personal": row.personal, "createdAt": row.created_at.isoformat(),
            "closedAt": row.closed_at.isoformat() if row.closed_at else None, "seats": row.seats,
            "unlinkedGuests": row.unlinked_guests, "people": list(row.people)}


class CallListView(_StaffView):
    def get(self, request, tenant_id, project_id):
        if set(request.query_params) - {"queue", "after"} or any(
                len(request.query_params.getlist(k)) > 1 for k in request.query_params):
            raise ValidationError("Unexpected query parameter.")
        queue = request.query_params.get("queue", "all")
        after = request.query_params.get("after")
        try:
            items, cursor = reads.list_calls(actor_id=request.user.pk, tenant_id=tenant_id, project_id=project_id,
                                             queue=queue, after=after)
        except (AccessUnavailable, services.CallsUnavailable):
            raise PermissionDenied("Calls unavailable.") from None
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return Response({"queue": queue, "calls": [_row(item) for item in items], "nextCursor": cursor})


class CallDetailView(_StaffView):
    def get(self, request, tenant_id, project_id, room_id):
        data = self.run(request, reads.call_detail, tenant_id=tenant_id, project_id=project_id, room_id=room_id)
        room = data["room"]
        return Response({
            "roomId": str(room.id), "title": room.title, "state": room.state, "recorded": room.recorded,
            "linkEnabled": room.link_enabled, "joinUrl": data["join_url"],
            "personal": {"contactId": str(room.contact_id), "name": room.contact.name,
                         "expiresAt": room.personal_expires_at.isoformat()} if room.contact_id else None,
            "createdAt": room.created_at.isoformat(), "closedAt": room.closed_at.isoformat() if room.closed_at else None,
            "seats": [_seat_body(seat) for seat in data["seats"]],
        })


class WebhookView(APIView):
    """LiveKit's webhook. Reached only on the stack's internal network (the web gateway has no route here and
    Django is not published); authenticated by the signed `Authorization` header alone, checked against the raw body.
    Answers carry no detail: 401 bad signature, 400 unusable event, 503 calls off or LiveKit unreachable (redelivery).
    """

    authentication_classes: ClassVar[list] = []
    permission_classes: ClassVar[list] = [AllowAny]
    parser_classes: ClassVar[list] = []
    renderer_classes: ClassVar[list] = [JSONRenderer]

    def post(self, request):
        try:
            declared = int(request.META.get("CONTENT_LENGTH") or 0)
        except ValueError:
            declared = WEBHOOK_LIMIT + 1
        if declared > WEBHOOK_LIMIT:
            return Response({"detail": "Too large."}, status=413)
        body = request.body
        if len(body) > WEBHOOK_LIMIT:
            return Response({"detail": "Too large."}, status=413)
        cfg = conf.current()
        try:
            verify_webhook(cfg, request.headers.get("Authorization", ""), body)
        except NotConfigured:
            return Response({"detail": "Unavailable."}, status=503)
        except jwt.PyJWTError:
            return Response({"detail": "Bad signature."}, status=401)
        try:
            outcome = webhooks.handle(json.loads(body))
        except (ValueError, webhooks.BadEvent):
            return Response({"detail": "Bad event."}, status=400)
        except (livekit.LiveKitUnavailable, NotConfigured):
            log.warning("calls webhook deferred")
            return Response({"detail": "Try again."}, status=503)
        return Response({"outcome": outcome})
