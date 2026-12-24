"""Present and explicitly confirm a selected Inbox reply on a qualified host."""
import json
from collections.abc import Callable
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from functools import partial
from uuid import UUID

from django.db import connections, transaction
from django.utils import timezone
from django_cfg.modules.django_generator.openapi.spectacular.schema import PathBasedAutoSchema
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.exceptions import APIException, AuthenticationFailed, ParseError, PermissionDenied
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from .drafts import (
    MAX_BODY_CHARS, MAX_RECIPIENTS, DraftUnavailable, ReplyTarget, _body,
    present_selected_review, save_selected_draft, selected_prepare_authority, selected_review_authority,
)
from .intents import IntentUnavailable, confirm_selected_send, selected_send_authority
from .models import SendIntent
from .registry import ALIAS, MailUnavailable
from .source_api import (
    MailAccessErrorSerializer, MailAuthenticationErrorSerializer,
    _InboxReadView, _InboxResponseSerializer,
)


@dataclass(frozen=True, slots=True, repr=False)
class SelectedReviewBinding:
    """hold() fences the exact actor, assignment epoch, revision and target until commit."""
    assignment_id: UUID
    target: ReplyTarget
    hold: Callable[[], AbstractContextManager[bool]]


class _ReviewConflict(APIException):
    status_code = 409
    default_detail = "This draft is unavailable for Review."


class _DraftConflict(APIException):
    status_code = 409
    default_detail = "This draft changed elsewhere."


class _ConfirmationConflict(APIException):
    status_code = 409
    default_detail = "This review can no longer be confirmed."


def _unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate field")
    return obj


class _ReviewJSONParser(JSONParser):
    # A review request contains only two UUIDs. Bound decoding before the host or primary is used.
    limit = 1024

    def parse(self, stream, media_type=None, parser_context=None):
        data = stream.read(self.limit + 1)
        if len(data) > self.limit:
            raise ParseError("Invalid review request.")
        try:
            return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_fields)
        except (UnicodeError, ValueError, RecursionError):
            raise ParseError("Invalid review request.") from None


_UUID_PATTERN = r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$"


@extend_schema_field({"type": "string", "format": "uuid", "pattern": _UUID_PATTERN})
class _CanonicalUUID(serializers.UUIDField):
    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        if str(value) != data:
            self.fail("invalid", value=data)
        return value


class _SelectedReplyRequest(_InboxResponseSerializer):
    revisionId = _CanonicalUUID()

    def to_internal_value(self, data):
        if not isinstance(data, dict) or data.keys() != self.fields.keys():
            raise serializers.ValidationError("Invalid review request.")
        return super().to_internal_value(data)


class SelectedReviewRequestSerializer(_SelectedReplyRequest):
    requestId = _CanonicalUUID()


class _DraftJSONParser(_ReviewJSONParser):
    # Two keys and the body: at most MAX_BODY_CHARS characters, each at most 12 bytes when JSON-escaped.
    limit = 1024 + 12 * MAX_BODY_CHARS


class SelectedDraftRequestSerializer(_InboxResponseSerializer):
    operationId = _CanonicalUUID()
    expectedNumber = serializers.IntegerField(min_value=0, max_value=2 ** 31 - 1)
    body = serializers.CharField(max_length=MAX_BODY_CHARS, trim_whitespace=False)

    def to_internal_value(self, data):
        if (not isinstance(data, dict) or data.keys() != self.fields.keys()
                or type(data.get("expectedNumber")) is not int or type(data.get("body")) is not str):
            raise serializers.ValidationError("Invalid draft request.")
        return super().to_internal_value(data)

    def validate_body(self, value):
        try:
            return _body(value)
        except DraftUnavailable:
            raise serializers.ValidationError("Invalid draft body.") from None


class SavedDraftSerializer(_InboxResponseSerializer):
    revisionId = serializers.UUIDField()
    number = serializers.IntegerField(min_value=1)


class SelectedDraftSaveSerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    draft = SavedDraftSerializer()


class SelectedConfirmationRequestSerializer(_SelectedReplyRequest):
    ticketId = _CanonicalUUID()


class SelectedConfirmationSerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    intentId = serializers.UUIDField()
    state = serializers.ChoiceField(choices=SendIntent.State.values)


class ReviewedDraftSerializer(_InboxResponseSerializer):
    revisionId = serializers.UUIDField()
    number = serializers.IntegerField(min_value=1)
    sender = serializers.EmailField(max_length=254)
    to = serializers.ListField(child=serializers.EmailField(), allow_empty=False, max_length=MAX_RECIPIENTS)
    cc = serializers.ListField(child=serializers.EmailField(), max_length=MAX_RECIPIENTS)
    bcc = serializers.ListField(child=serializers.EmailField(), max_length=MAX_RECIPIENTS)
    subject = serializers.CharField(max_length=500, allow_blank=True, trim_whitespace=False)
    body = serializers.CharField(max_length=MAX_BODY_CHARS, trim_whitespace=False)


class SelectedReviewSerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    ticketId = serializers.UUIDField()
    expiresAt = serializers.DateTimeField()
    draft = ReviewedDraftSerializer()


class _SelectedReplyView(_InboxReadView):
    host = None
    http_method_names = ["post"]
    parser_classes = [_ReviewJSONParser]
    conflict = _ReviewConflict

    def request_fields(self, request, serializer_class):
        if request.query_params:
            raise ParseError("Unexpected query.")
        body = serializer_class(data=request.data)
        if not body.is_valid():
            raise ParseError("Invalid review request.")
        return body.validated_data

    def validate_session(self, request):
        auth = request.successful_authenticator
        raw = auth.get_raw_token(auth.get_header(request))
        validate_token = partial(auth.get_validated_token, raw)
        if auth.get_user(validate_token()).pk != request.user.pk:
            raise AuthenticationFailed()
        return validate_token

    @contextmanager
    def assignment(self, request, reader, tenant_id, project_id, source_id, revision_id):
        db = connections[ALIAS]
        if self.host is None or db.in_atomic_block or not db.get_autocommit():
            raise PermissionDenied("Mail source unavailable.")
        try:
            initial = self.local_reader(request, reader, tenant_id, project_id, source_id)()
            binding = self.host.resolve(initial, revision_id)
            if (type(binding) is not SelectedReviewBinding or type(binding.assignment_id) is not UUID
                    or type(binding.target) is not ReplyTarget):
                raise PermissionDenied("Mail source unavailable.")
            with binding.hold() as current:
                if current is not True or db.in_atomic_block or not db.get_autocommit():
                    raise PermissionDenied("Mail source unavailable.")
                yield initial, binding
        except (MailUnavailable, PermissionDenied, TimeoutError, DraftUnavailable, IntentUnavailable) as denied:
            # Local revocation may first appear as a changed authority snapshot.
            self.validate_session(request)
            if isinstance(denied, (DraftUnavailable, IntentUnavailable)):
                raise self.conflict() from None
            raise PermissionDenied("Mail source unavailable.") from None


class SelectedReviewView(_SelectedReplyView):
    def post(self, request, tenant_id, project_id, source_id):
        fields = self.request_fields(request, SelectedReviewRequestSerializer)
        revision_id = fields["revisionId"]
        with self.assignment(request, selected_review_authority, tenant_id, project_id,
                             source_id, revision_id) as (initial, binding):
            read = partial(present_selected_review, initial=initial, assignment_id=binding.assignment_id,
                           target=binding.target, revision_id=revision_id, request_id=fields["requestId"])
            with transaction.atomic(using=ALIAS, durable=True):
                review = self.local_reader(request, read, tenant_id, project_id, source_id)()
                if timezone.now() >= review.expires_at:
                    raise DraftUnavailable()
        # A slow commit or host lease release may outlive this ticket.
        if timezone.now() >= review.expires_at:
            raise _ReviewConflict()
        return Response({
            "sourceId": str(source_id), "ticketId": str(review.ticket_id),
            "expiresAt": review.expires_at.isoformat(),
            "draft": {"revisionId": str(review.receipt.revision_id), "number": review.receipt.number,
                      "sender": review.sender, "to": list(review.target.to), "cc": list(review.target.cc),
                      "bcc": list(review.target.bcc), "subject": review.target.subject, "body": review.body},
        })

    post.schema = PathBasedAutoSchema()
    post = extend_schema(
        operation_id="crm_present_selected_review", request=SelectedReviewRequestSerializer,
        responses={200: SelectedReviewSerializer, 400: MailAccessErrorSerializer,
                   401: MailAuthenticationErrorSerializer, 403: MailAccessErrorSerializer,
                   406: MailAccessErrorSerializer, 409: MailAccessErrorSerializer, 415: MailAccessErrorSerializer},
    )(post)


class SelectedDraftSaveView(_SelectedReplyView):
    """Save what the person typed as the next revision, under the host's live re-read of the thread."""
    parser_classes = [_DraftJSONParser]
    conflict = _DraftConflict

    def post(self, request, tenant_id, project_id, source_id):
        fields = self.request_fields(request, SelectedDraftRequestSerializer)
        with self.assignment(request, selected_prepare_authority, tenant_id, project_id,
                             source_id, None) as (initial, binding):
            save = partial(save_selected_draft, initial=initial, target=binding.target,
                           expected_number=fields["expectedNumber"], operation_id=fields["operationId"],
                           body=fields["body"])
            with transaction.atomic(using=ALIAS, durable=True):
                receipt = self.local_reader(request, save, tenant_id, project_id, source_id)()
        return Response({"sourceId": str(source_id),
                         "draft": {"revisionId": str(receipt.revision_id), "number": receipt.number}})

    post.schema = PathBasedAutoSchema()
    post = extend_schema(
        operation_id="crm_save_selected_draft", request=SelectedDraftRequestSerializer,
        responses={200: SelectedDraftSaveSerializer, 400: MailAccessErrorSerializer,
                   401: MailAuthenticationErrorSerializer, 403: MailAccessErrorSerializer,
                   406: MailAccessErrorSerializer, 409: MailAccessErrorSerializer, 415: MailAccessErrorSerializer},
    )(post)


class SelectedConfirmationView(_SelectedReplyView):
    conflict = _ConfirmationConflict

    def post(self, request, tenant_id, project_id, source_id):
        fields = self.request_fields(request, SelectedConfirmationRequestSerializer)
        revision_id = fields["revisionId"]
        with self.assignment(request, selected_send_authority, tenant_id, project_id,
                             source_id, revision_id) as (initial, binding):
            receipt = confirm_selected_send(
                user_id=request.user.pk, tenant_id=tenant_id, project_id=project_id, source_id=source_id,
                initial=initial, target=binding.target, revision_id=revision_id, ticket_id=fields["ticketId"],
                assignment_id=binding.assignment_id, validate_session=partial(self.validate_session, request),
            )
        return Response({"sourceId": str(source_id), "intentId": str(receipt.intent_id), "state": receipt.state})

    post.schema = PathBasedAutoSchema()
    post = extend_schema(
        operation_id="crm_confirm_selected_review", request=SelectedConfirmationRequestSerializer,
        responses={200: SelectedConfirmationSerializer, 400: MailAccessErrorSerializer,
                   401: MailAuthenticationErrorSerializer, 403: MailAccessErrorSerializer,
                   406: MailAccessErrorSerializer, 409: MailAccessErrorSerializer, 415: MailAccessErrorSerializer},
    )(post)
