"""Internal Inbox reads. Each view requires an explicit host mount."""
import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from hmac import compare_digest
from uuid import UUID

import httpx
from asgiref.sync import async_to_sync, sync_to_async
from django.contrib.auth import get_user_model
from django.db import connections, router, transaction
from django.utils.cache import patch_vary_headers
from django.utils.decorators import method_decorator
from django_cfg.middleware.authentication import JWTAuthenticationWithLastLogin
from django_cfg.modules.django_generator.openapi.spectacular.schema import PathBasedAutoSchema
from drf_spectacular.extensions import OpenApiSerializerExtension
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, PolymorphicProxySerializer, extend_schema, extend_schema_field
from pydantic import SecretStr
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from .drafts import MAX_BODY_CHARS, preview_draft_revision
from .nylas_source import READ_SECONDS, SandboxSource, SourceUnavailable
from .provider_targets import NylasTarget
from .registry import ALIAS, MailUnavailable, read_selected_conversation, selected_thread_scope
from .selected_thread import read_selected_thread
from .selected_receipt import read_selected_receipt
from .models import SendIntent


class SelectedConversationSerializer(serializers.Serializer):
    sourceId = serializers.UUIDField()
    observation = serializers.ChoiceField(choices=("complete", "incomplete", "stale"))


class MailAccessErrorSerializer(serializers.Serializer):
    detail = serializers.CharField()


class MailAuthenticationErrorSerializer(MailAccessErrorSerializer):
    code = serializers.CharField(required=False)
    messages = serializers.ListField(child=serializers.DictField(child=serializers.CharField()), required=False)


# Native authentication can update last_login. Finish that write before taking the tenant lock.
@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class _InboxReadView(APIView):
    schema = PathBasedAutoSchema()
    authentication_classes = [JWTAuthenticationWithLastLogin]
    permission_classes = [IsAuthenticated]
    renderer_classes = [JSONRenderer]
    http_method_names = ["get"]
    allowed_query_parameters = frozenset()

    def perform_content_negotiation(self, request, force=False):
        # Authenticate and validate every query uniformly, including DRF's reserved format parameter.
        if set(request.query_params) - self.allowed_query_parameters:
            renderer, = self.get_renderers()
            return renderer, renderer.media_type
        return super().perform_content_negotiation(request, force=force)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        patch_vary_headers(response, ("Authorization",))
        return response

    def local_reader(self, request, reader, tenant_id, project_id, source_id):
        return self.scoped_reader(request, reader, tenant_id=tenant_id, project_id=project_id, source_id=source_id)

    def scoped_reader(self, request, reader, **scope):
        if set(request.query_params) - self.allowed_query_parameters:
            raise ValidationError("Unexpected query.")
        auth = request.successful_authenticator
        if type(auth) is not JWTAuthenticationWithLastLogin or router.db_for_read(get_user_model()) != ALIAS:
            raise PermissionDenied("Mail source unavailable.")
        raw = auth.get_raw_token(auth.get_header(request))
        actor = request.user.pk

        def snapshot():
            try:
                with transaction.atomic(using=ALIAS):
                    result = reader(user_id=actor, **scope)
                    # A request waiting on a tenant or account lock can outlive its token.
                    if auth.get_user(auth.get_validated_token(raw)).pk != actor:
                        raise AuthenticationFailed()
                    return result
            except MailUnavailable:
                raise PermissionDenied("Mail source unavailable.") from None

        return snapshot


class SelectedConversationView(_InboxReadView):
    def get(self, request, tenant_id, project_id, source_id):
        snapshot = self.local_reader(request, read_selected_conversation, tenant_id, project_id, source_id)
        return Response(snapshot())

    get.schema = PathBasedAutoSchema()
    get = extend_schema(
        operation_id="crm_selected_conversation",
        responses={200: SelectedConversationSerializer, 400: list[str],
                   401: MailAuthenticationErrorSerializer, 403: MailAccessErrorSerializer},
    )(get)


class _InboxResponseSerializer(serializers.Serializer):
    """Inbox display objects expose only the fields declared for that state."""


class _InboxResponseSchema(OpenApiSerializerExtension):
    target_class = _InboxResponseSerializer
    match_subclasses = True

    def map_serializer(self, auto_schema, direction):
        schema = auto_schema._map_serializer(self.target, direction, bypass_extensions=True)
        return {**schema, "additionalProperties": False}


class ThreadMessageSerializer(_InboxResponseSerializer):
    author = serializers.EmailField()
    receivedAt = serializers.DateTimeField()
    body = serializers.CharField(max_length=16000)


class ReadyThreadSerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    state = serializers.ChoiceField(choices=("ready",))
    messages = ThreadMessageSerializer(many=True, allow_empty=False, max_length=20)


class WithheldThreadSerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    state = serializers.ChoiceField(choices=("incomplete", "stale", "unavailable"))


@dataclass(frozen=True, slots=True, repr=False)
class SelectedThreadBinding:
    """Trusted host resolution. current() must verify the original whole-thread assignment and epoch."""
    spec: SandboxSource
    key: SecretStr
    transport_factory: Callable[[], httpx.AsyncBaseTransport]
    reserve_read: Callable[[], Awaitable[bool]]
    current: Callable[[], Awaitable[bool]]
    target: NylasTarget

    def matches(self, scope):
        spec, target = self.spec, self.target
        return (type(spec) is SandboxSource and type(target) is NylasTarget
                and spec.binding.matches(scope)
                and (spec.tenant_id, spec.project_id, spec.route_id, spec.mailbox_email, spec.occurrence_ref)
                == (scope.tenant_id, scope.project_id, scope.route_id, scope.sender_address, scope.occurrence_ref)
                and target.matches(scope.mailbox_id, scope.incarnation, scope.binding_generation)
                and (target.region, target.grant_id, target.thread_id, target.parent_id)
                == (spec.region, spec.grant_id, spec.thread_id, spec.parent_id)
                and compare_digest(target.fingerprint(to=(spec.peer_email,), cc=(), bcc=(),
                                                      subject="Re: " + spec.subject), scope.provider_target_sha256))


class _ObservationChanged(Exception):
    def __init__(self, state):
        self.state = state


def _changed_observation(initial, fresh):
    if fresh.authority_version != initial.authority_version:
        raise PermissionDenied("Mail source unavailable.")
    if fresh != initial:
        return fresh.observation if fresh.observation != "complete" else "unavailable"
    return None


async def _read_bound_thread(binding, initial, snapshot):
    async def check_assignment():
        if await binding.current() is not True:
            raise PermissionDenied("Mail source unavailable.")

    async def current():
        # Host and local checks run outside any transaction spanning provider I/O.
        await check_assignment()
        changed = _changed_observation(initial, await sync_to_async(snapshot)())
        if changed:
            raise _ObservationChanged(changed)
        return True

    async with asyncio.timeout(READ_SECONDS):
        try:
            messages = await read_selected_thread(
                binding.spec, source_sha256=initial.source_sha256, target_sha256=initial.provider_target_sha256,
                key=binding.key, transport_factory=binding.transport_factory,
                current=current, reserve_read=binding.reserve_read)
        except SourceUnavailable:
            # Re-evaluate access even when the provider refused or supplied an incomplete page.
            await current()
            raise
        # Bracket the potentially blocking local check with the same host grant epoch.
        # After this second check the success path performs no blocking work.
        await current()
        await check_assignment()
        return messages


class SelectedThreadView(_InboxReadView):
    host = None

    def get(self, request, tenant_id, project_id, source_id):
        snapshot = self.local_reader(request, selected_thread_scope, tenant_id, project_id, source_id)
        if self.host is None or connections[ALIAS].in_atomic_block or not connections[ALIAS].get_autocommit():
            raise PermissionDenied("Mail source unavailable.")
        initial = snapshot()
        body = {"sourceId": str(source_id), "state": initial.observation}
        if initial.observation != "complete":
            return Response(body)
        try:
            binding = self.host.resolve(initial)
            if binding is None:
                raise PermissionDenied("Mail source unavailable.")
            if type(binding) is not SelectedThreadBinding or not binding.matches(initial):
                raise SourceUnavailable()
            messages = async_to_sync(_read_bound_thread)(binding, initial, snapshot)
        except _ObservationChanged as change:
            body["state"] = change.state
        except (SourceUnavailable, TimeoutError):
            body["state"] = "unavailable"
        else:
            return Response({"sourceId": str(source_id), "state": "ready", "messages": messages})
        # A failed or slow resolver can still outlive the local grant or native session.
        with transaction.atomic(using=ALIAS):
            changed = _changed_observation(initial, snapshot())
            if changed:
                return Response({"sourceId": str(source_id), "state": changed})
            return Response(body)

    get.schema = PathBasedAutoSchema()
    get = extend_schema(
        operation_id="crm_selected_thread",
        responses={200: PolymorphicProxySerializer(
            component_name="SelectedThreadResponse", resource_type_field_name="state",
            serializers={"ready": ReadyThreadSerializer, **dict.fromkeys(
                ("incomplete", "stale", "unavailable"), WithheldThreadSerializer)}),
            400: list[str], 401: MailAuthenticationErrorSerializer, 403: MailAccessErrorSerializer},
    )(get)


class DraftPreviewSerializer(_InboxResponseSerializer):
    revisionId = serializers.UUIDField()
    number = serializers.IntegerField(min_value=1)
    sender = serializers.EmailField(max_length=254)
    body = serializers.CharField(max_length=MAX_BODY_CHARS, trim_whitespace=False)


class ReadyDraftPreviewSerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    state = serializers.ChoiceField(choices=("ready",))
    draft = DraftPreviewSerializer()


class WithheldDraftPreviewSerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    state = serializers.ChoiceField(choices=("unavailable",))


class SelectedDraftPreviewView(_InboxReadView):
    allowed_query_parameters = frozenset({"revision_id"})

    def get(self, request, tenant_id, project_id, source_id):
        values = request.query_params.getlist("revision_id")
        revision_id = None
        if values:
            if len(values) != 1:
                raise ValidationError("Expected one revision ID.")
            try:
                revision_id = UUID(values[0])
            except ValueError:
                raise ValidationError("Invalid revision ID.") from None
            if str(revision_id) != values[0]:
                raise ValidationError("Invalid revision ID.")
        read = partial(preview_draft_revision, revision_id=revision_id)
        snapshot = self.local_reader(request, read, tenant_id, project_id, source_id)
        return Response(snapshot())

    get.schema = PathBasedAutoSchema()
    get = extend_schema(
        operation_id="crm_selected_draft_preview",
        parameters=[OpenApiParameter("revision_id", OpenApiTypes.UUID, OpenApiParameter.QUERY,
                                     pattern=r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$",
                                     description="Require this exact current revision, in canonical UUID format.")],
        responses={
            200: PolymorphicProxySerializer(
                component_name="SelectedDraftPreviewResponse", resource_type_field_name="state",
                serializers={"ready": ReadyDraftPreviewSerializer, "unavailable": WithheldDraftPreviewSerializer}),
            400: list[str], 401: MailAuthenticationErrorSerializer,
            403: MailAccessErrorSerializer, 406: MailAccessErrorSerializer,
        },
    )(get)


class UnobservedReceiptProviderSerializer(_InboxResponseSerializer):
    state = serializers.ChoiceField(choices=("unobserved",))


class ObservedReceiptProviderSerializer(_InboxResponseSerializer):
    state = serializers.ChoiceField(choices=("accepted", "unknown", "transmitted"))
    observedAt = serializers.DateTimeField()


class SelectedReceiptSerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    intentId = serializers.UUIDField()
    state = serializers.ChoiceField(choices=SendIntent.State.values)
    recordedAt = serializers.DateTimeField()
    provider = serializers.SerializerMethodField()
    conflict = serializers.BooleanField()
    consent = serializers.ChoiceField(choices=("observed", "they_wrote", "none"), help_text="they_wrote: answered because they wrote to us; nobody ever said more.")

    @extend_schema_field(PolymorphicProxySerializer(component_name="SelectedReceiptProvider",
        resource_type_field_name="state", serializers={"unobserved": UnobservedReceiptProviderSerializer,
            **dict.fromkeys(("accepted", "unknown", "transmitted"), ObservedReceiptProviderSerializer)}))
    def get_provider(self, obj):
        return obj["provider"]


class SelectedReceiptView(_InboxReadView):
    def get(self, request, tenant_id, project_id, source_id, intent_id):
        snapshot = self.local_reader(request, partial(read_selected_receipt, intent_id=intent_id),
                                     tenant_id, project_id, source_id)
        auth = request.successful_authenticator
        raw = auth.get_raw_token(auth.get_header(request))
        try:
            receipt = snapshot()
        except PermissionDenied:
            # A simultaneous grant withdrawal can be the first observed loss. Give
            # an expired or revoked native session the same 401 as the success path.
            if auth.get_user(auth.get_validated_token(raw)).pk != request.user.pk:
                raise AuthenticationFailed()
            auth.get_validated_token(raw)
            raise
        # local_reader rechecked the account under the tenant lock. A blocking
        # account lookup or commit can outlive the token it verified before that read.
        auth.get_validated_token(raw)
        return Response(receipt)

    get.schema = PathBasedAutoSchema()
    get = extend_schema(
        operation_id="crm_selected_receipt",
        responses={200: SelectedReceiptSerializer, 400: list[str], 401: MailAuthenticationErrorSerializer,
                   403: MailAccessErrorSerializer, 406: MailAccessErrorSerializer},
    )(get)
