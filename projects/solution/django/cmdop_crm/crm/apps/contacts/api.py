"""Authenticated HTTP contracts for the native, project-scoped directory."""
from typing import ClassVar
from uuid import UUID

from django.contrib.auth import get_user_model
from django.db import router, transaction
from django.utils.cache import patch_vary_headers
from django.utils.decorators import method_decorator
from django_cfg.middleware.authentication import JWTAuthenticationWithLastLogin
from django_cfg.modules.django_generator.openapi.spectacular.schema import (
    PathBasedAutoSchema,
)
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.exceptions import (
    AuthenticationFailed,
    PermissionDenied,
    ValidationError,
)
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from cmdop_crm.access.services import ALIAS, AccessUnavailable

from .channels import DuplicateChannel, add_channel, mark_contact, read_channels, retire_channel
from .models import Note
from .notes import TEXT_LIMIT, add_note, read_notes, set_note_present
from .presence import RecordInUse, set_presence
from .restrictions import MarkStays, ReleaseRefused, read_restrictions, release_restriction
from .services import (
    CommandConflict,
    VersionConflict,
    create_record,
    get_directory_access,
    get_record,
    list_affiliations,
    list_records,
    rename_record,
    set_affiliation,
)


class DirectoryCardSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=("contact", "company"))
    name = serializers.CharField(max_length=255)
    version = serializers.IntegerField(min_value=1)
    projectVersion = serializers.IntegerField(source="project_version", min_value=1)


class DirectoryErrorSerializer(serializers.Serializer):
    detail = serializers.CharField()


class DirectoryPageSerializer(serializers.Serializer):
    records = DirectoryCardSerializer(many=True, max_length=100)
    nextCursor = serializers.UUIDField(allow_null=True)


class DirectoryCreateSerializer(serializers.Serializer):
    commandId = serializers.UUIDField()
    name = serializers.CharField(max_length=255, trim_whitespace=False, allow_blank=False)

    def to_internal_value(self, data):
        if not hasattr(data, "keys") or set(data.keys()) - set(self.fields):
            raise serializers.ValidationError({"non_field_errors": ["Unexpected create field."]})
        return super().to_internal_value(data)


class DirectoryRenameSerializer(serializers.Serializer):
    commandId = serializers.UUIDField()
    expectedVersion = serializers.IntegerField(min_value=1)
    name = serializers.CharField(max_length=255, trim_whitespace=False, allow_blank=False)

    def to_internal_value(self, data):
        if not hasattr(data, "keys") or set(data.keys()) - set(self.fields):
            raise serializers.ValidationError({"non_field_errors": ["Unexpected edit field."]})
        if type(data.get("expectedVersion")) is not int:
            raise serializers.ValidationError({"expectedVersion": ["An integer version is required."]})
        return super().to_internal_value(data)


class AffiliationCardSerializer(DirectoryCardSerializer):
    relationVersion = serializers.IntegerField(source="relation_version", min_value=1)


class AffiliationPageSerializer(serializers.Serializer):
    records = AffiliationCardSerializer(many=True, max_length=100)
    nextCursor = serializers.UUIDField(allow_null=True)


class AffiliationStateSerializer(serializers.Serializer):
    contactId = serializers.UUIDField(source="contact_id")
    companyId = serializers.UUIDField(source="company_id")
    active = serializers.BooleanField()
    relationVersion = serializers.IntegerField(source="relation_version", min_value=1)


class AffiliationChangeSerializer(serializers.Serializer):
    commandId = serializers.UUIDField()
    expectedVersion = serializers.IntegerField(min_value=0)
    active = serializers.BooleanField()

    def to_internal_value(self, data):
        if not hasattr(data, "keys") or set(data.keys()) - set(self.fields):
            raise serializers.ValidationError({"non_field_errors": ["Unexpected relation field."]})
        if type(data.get("expectedVersion")) is not int:
            raise serializers.ValidationError({"expectedVersion": ["An integer version is required."]})
        if type(data.get("active")) is not bool:
            raise serializers.ValidationError({"active": ["A boolean state is required."]})
        return super().to_internal_value(data)


class PresenceChangeSerializer(serializers.Serializer):
    commandId = serializers.UUIDField()
    present = serializers.BooleanField()

    def to_internal_value(self, data):
        if not hasattr(data, "keys") or set(data.keys()) - set(self.fields):
            raise serializers.ValidationError({"non_field_errors": ["Unexpected presence field."]})
        if type(data.get("present")) is not bool:
            raise serializers.ValidationError({"present": ["A boolean state is required."]})
        return super().to_internal_value(data)


class PresenceRefusalSerializer(DirectoryErrorSerializer):
    reason = serializers.ChoiceField(choices=("open_deal", "do_not_contact"))


class PresenceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=("contact", "company"))
    name = serializers.CharField(max_length=255)
    present = serializers.BooleanField()
    projectVersion = serializers.IntegerField(source="project_version", min_value=1)


class DirectoryAccessSerializer(serializers.Serializer):
    read = serializers.BooleanField()
    create = serializers.BooleanField()
    identityChange = serializers.BooleanField(source="identity_change")
    relationChange = serializers.BooleanField(source="relation_change")


class _DirectoryView(APIView):
    authentication_classes: ClassVar[list[type]] = [JWTAuthenticationWithLastLogin]
    permission_classes: ClassVar[list[type]] = [IsAuthenticated]
    renderer_classes: ClassVar[list[type]] = [JSONRenderer]
    schema = PathBasedAutoSchema()

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        patch_vary_headers(response, ("Authorization",))
        return response

    @staticmethod
    def current_session(request):
        auth = request.successful_authenticator
        if type(auth) is not JWTAuthenticationWithLastLogin or router.db_for_read(get_user_model()) != ALIAS:
            raise PermissionDenied("Directory unavailable.")
        raw = auth.get_raw_token(auth.get_header(request))
        return auth, raw, request.user.pk

    @staticmethod
    def verify_session(auth, raw, actor_id):
        current = auth.get_user(auth.get_validated_token(raw))
        if current.pk != actor_id:
            raise AuthenticationFailed("Authentication required.")

    @staticmethod
    def reject_query(request, allowed=()):
        if set(request.query_params) - set(allowed):
            raise ValidationError("Unexpected query parameter.")

    def scoped_read(self, request, reader, **scope):
        auth, raw, actor_id = self.current_session(request)
        try:
            with transaction.atomic(using=ALIAS):
                result = reader(actor_id=actor_id, **scope)
                # Recheck after the tenant-scoped read. A revoked/expired JWT never
                # publishes a result obtained while this request was waiting.
                self.verify_session(auth, raw, actor_id)
                return result
        except AccessUnavailable:
            raise PermissionDenied("Directory unavailable.") from None


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class DirectoryCollectionView(_DirectoryView):
    """GET a stable keyset page or POST one idempotent Contact/Company create."""

    def get(self, request, tenant_id, project_id, kind):
        self.reject_query(request, {"search", "limit", "after"})
        for name in ("search", "limit", "after"):
            if len(request.query_params.getlist(name)) > 1:
                raise ValidationError(f"Repeated {name} parameter.")
        search = request.query_params.get("search", "")
        raw_limit = request.query_params.get("limit", "50")
        after_text = request.query_params.get("after")
        try:
            limit = int(raw_limit)
            after = UUID(after_text) if after_text is not None else None
        except (TypeError, ValueError):
            raise ValidationError("Invalid directory page.") from None
        if str(limit) != raw_limit or (after is not None and str(after) != after_text):
            raise ValidationError("Invalid directory page.")
        try:
            rows = self.scoped_read(request, list_records, tenant_id=tenant_id, project_id=project_id,
                                    kind=kind, search=search, limit=limit, after_id=after)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        next_cursor = rows[-1].id if len(rows) == limit else None
        return Response(DirectoryPageSerializer({"records": rows, "nextCursor": next_cursor}).data)

    get = extend_schema(
        tags=["crm"],
        operation_id="crm_directory_list",
        parameters=[
            OpenApiParameter("tenant_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("project_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("kind", OpenApiTypes.STR, OpenApiParameter.PATH,
                             enum=("contact", "company")),
            OpenApiParameter("search", OpenApiTypes.STR, OpenApiParameter.QUERY, required=False),
            OpenApiParameter("limit", OpenApiTypes.INT, OpenApiParameter.QUERY, required=False),
            OpenApiParameter("after", OpenApiTypes.UUID, OpenApiParameter.QUERY, required=False),
        ],
        responses={200: DirectoryPageSerializer, 400: list[str], 401: DirectoryErrorSerializer, 403: DirectoryErrorSerializer},
    )(get)

    def post(self, request, tenant_id, project_id, kind):
        self.reject_query(request)
        incoming = DirectoryCreateSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        auth, raw, actor_id = self.current_session(request)
        values = incoming.validated_data
        try:
            # Keep the service's own transaction nested under this fence. The
            # account lock taken by create_record serializes with deactivation;
            # session revalidation occurs before the outer transaction commits.
            with transaction.atomic(using=ALIAS):
                card = create_record(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id,
                                     kind=kind, name=values["name"], command_id=values["commandId"])
                self.verify_session(auth, raw, actor_id)
        except AccessUnavailable:
            raise PermissionDenied("Directory unavailable.") from None
        except CommandConflict:
            return Response({"detail": "Command already used with different input."}, status=409)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return Response(DirectoryCardSerializer(card).data, status=200)

    post = extend_schema(
        tags=["crm"],
        operation_id="crm_directory_create",
        parameters=[
            OpenApiParameter("tenant_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("project_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("kind", OpenApiTypes.STR, OpenApiParameter.PATH,
                             enum=("contact", "company")),
        ],
        request=DirectoryCreateSerializer,
        responses={200: DirectoryCardSerializer, 400: list[str], 401: DirectoryErrorSerializer,
                   403: DirectoryErrorSerializer, 409: DirectoryErrorSerializer},
    )(post)


SEARCH_PAGE = 25


class DirectorySearchSerializer(serializers.Serializer):
    search = serializers.CharField(max_length=255)
    after = serializers.UUIDField(allow_null=True)

    def to_internal_value(self, data):
        if not hasattr(data, "keys") or set(data.keys()) != {"search", "after"}:
            raise serializers.ValidationError({"non_field_errors": ["Unexpected field."]})
        return super().to_internal_value(data)


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class DirectorySearchView(_DirectoryView):
    """POST, and it only reads: one page of the people or companies with these words in the name. A name stands in the body, in no access log."""

    def post(self, request, tenant_id, project_id, kind):
        self.reject_query(request)
        incoming = DirectorySearchSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        try:
            rows = self.scoped_read(request, list_records, tenant_id=tenant_id, project_id=project_id, kind=kind,
                                    search=incoming.validated_data["search"], limit=SEARCH_PAGE, after_id=incoming.validated_data["after"])
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return Response(DirectoryPageSerializer({"records": rows, "nextCursor": rows[-1].id if len(rows) == SEARCH_PAGE else None}).data)

    post = extend_schema(
        tags=["crm"], operation_id="crm_directory_search",
        parameters=[OpenApiParameter("tenant_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
                    OpenApiParameter("project_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
                    OpenApiParameter("kind", OpenApiTypes.STR, OpenApiParameter.PATH, enum=("contact", "company"))],
        request=DirectorySearchSerializer,
        responses={200: DirectoryPageSerializer, 400: list[str], 401: DirectoryErrorSerializer, 403: DirectoryErrorSerializer},
    )(post)


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class DirectoryDetailView(_DirectoryView):
    def get(self, request, tenant_id, project_id, kind, record_id):
        self.reject_query(request)
        try:
            card = self.scoped_read(request, get_record, tenant_id=tenant_id, project_id=project_id,
                                    kind=kind, record_id=record_id)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return Response(DirectoryCardSerializer(card).data)

    get = extend_schema(
        tags=["crm"],
        operation_id="crm_directory_detail",
        parameters=[
            OpenApiParameter("tenant_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("project_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("kind", OpenApiTypes.STR, OpenApiParameter.PATH,
                             enum=("contact", "company")),
            OpenApiParameter("record_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
        ],
        responses={200: DirectoryCardSerializer, 400: list[str], 401: DirectoryErrorSerializer, 403: DirectoryErrorSerializer},
    )(get)

    def put(self, request, tenant_id, project_id, kind, record_id):
        """Replace the shared identity's editable name at an exact expected version.

        PUT, not PATCH: every body field is required, and the published schema says so.
        """
        self.reject_query(request)
        incoming = DirectoryRenameSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        auth, raw, actor_id = self.current_session(request)
        values = incoming.validated_data
        try:
            with transaction.atomic(using=ALIAS):
                card = rename_record(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id,
                                     kind=kind, record_id=record_id, name=values["name"],
                                     expected_version=values["expectedVersion"],
                                     command_id=values["commandId"])
                self.verify_session(auth, raw, actor_id)
        except AccessUnavailable:
            raise PermissionDenied("Directory unavailable.") from None
        except CommandConflict:
            return Response({"detail": "Command already used with different input."}, status=409)
        except VersionConflict:
            return Response({"detail": "Record changed; reload before editing."}, status=409)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return Response(DirectoryCardSerializer(card).data)

    put = extend_schema(
        tags=["crm"],
        operation_id="crm_directory_rename",
        parameters=[
            OpenApiParameter("tenant_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("project_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("kind", OpenApiTypes.STR, OpenApiParameter.PATH,
                             enum=("contact", "company")),
            OpenApiParameter("record_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
        ],
        request=DirectoryRenameSerializer,
        responses={200: DirectoryCardSerializer, 400: list[str], 401: DirectoryErrorSerializer,
                   403: DirectoryErrorSerializer, 409: DirectoryErrorSerializer},
    )(put)


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class DirectoryPresenceView(_DirectoryView):
    """POST: remove a person or a company from this project, or bring it back. 422: the person stays, with the reason."""

    def post(self, request, tenant_id, project_id, kind, record_id):
        self.reject_query(request)
        incoming = PresenceChangeSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        auth, raw, actor_id = self.current_session(request)
        values = incoming.validated_data
        try:
            with transaction.atomic(using=ALIAS):
                state = set_presence(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id, kind=kind,
                                     record_id=record_id, present=values["present"], command_id=values["commandId"])
                self.verify_session(auth, raw, actor_id)
        except AccessUnavailable:
            raise PermissionDenied("Directory unavailable.") from None
        except CommandConflict:
            return Response({"detail": "Command already used with different input."}, status=409)
        except RecordInUse as stays:
            return Response({"detail": "This person stays in People.", "reason": str(stays)}, status=422)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return Response(PresenceSerializer(state).data)

    post = extend_schema(
        tags=["crm"],
        operation_id="crm_directory_presence",
        parameters=[
            OpenApiParameter("tenant_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("project_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("kind", OpenApiTypes.STR, OpenApiParameter.PATH, enum=("contact", "company")),
            OpenApiParameter("record_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
        ],
        request=PresenceChangeSerializer,
        responses={200: PresenceSerializer, 400: list[str], 401: DirectoryErrorSerializer, 403: DirectoryErrorSerializer,
                   409: DirectoryErrorSerializer, 422: PresenceRefusalSerializer},
    )(post)


def _page_params(request):
    for name in ("limit", "after"):
        if len(request.query_params.getlist(name)) > 1:
            raise ValidationError(f"Repeated {name} parameter.")
    raw_limit = request.query_params.get("limit", "50")
    after_text = request.query_params.get("after")
    try:
        limit = int(raw_limit)
        after = UUID(after_text) if after_text is not None else None
    except (TypeError, ValueError):
        raise ValidationError("Invalid directory page.") from None
    if str(limit) != raw_limit or (after is not None and str(after) != after_text):
        raise ValidationError("Invalid directory page.")
    return limit, after


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class DirectoryAffiliationsView(_DirectoryView):
    """GET the active, visible affiliations of one record in this project."""

    def get(self, request, tenant_id, project_id, kind, record_id):
        self.reject_query(request, {"limit", "after"})
        limit, after = _page_params(request)
        try:
            rows = self.scoped_read(request, list_affiliations, tenant_id=tenant_id, project_id=project_id,
                                    kind=kind, record_id=record_id, limit=limit, after_id=after)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        next_cursor = rows[-1].id if len(rows) == limit else None
        return Response(AffiliationPageSerializer({"records": rows, "nextCursor": next_cursor}).data)

    get = extend_schema(
        tags=["crm"],
        operation_id="crm_directory_affiliations",
        parameters=[
            OpenApiParameter("tenant_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("project_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("kind", OpenApiTypes.STR, OpenApiParameter.PATH,
                             enum=("contact", "company")),
            OpenApiParameter("record_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("limit", OpenApiTypes.INT, OpenApiParameter.QUERY, required=False),
            OpenApiParameter("after", OpenApiTypes.UUID, OpenApiParameter.QUERY, required=False),
        ],
        responses={200: AffiliationPageSerializer, 400: list[str], 401: DirectoryErrorSerializer,
                   403: DirectoryErrorSerializer},
    )(get)


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class DirectoryAffiliationView(_DirectoryView):
    """PUT the wanted state of one Contact-Company edge at an exact expected version (0 = never linked)."""

    def put(self, request, tenant_id, project_id, contact_id, company_id):
        self.reject_query(request)
        incoming = AffiliationChangeSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        auth, raw, actor_id = self.current_session(request)
        values = incoming.validated_data
        try:
            with transaction.atomic(using=ALIAS):
                state = set_affiliation(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id,
                                        contact_id=contact_id, company_id=company_id, active=values["active"],
                                        expected_version=values["expectedVersion"],
                                        command_id=values["commandId"])
                self.verify_session(auth, raw, actor_id)
        except AccessUnavailable:
            raise PermissionDenied("Directory unavailable.") from None
        except CommandConflict:
            return Response({"detail": "Command already used with different input."}, status=409)
        except VersionConflict:
            return Response({"detail": "Relation changed; reload before editing."}, status=409)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return Response(AffiliationStateSerializer(state).data)

    put = extend_schema(
        tags=["crm"],
        operation_id="crm_directory_affiliation_set",
        parameters=[
            OpenApiParameter("tenant_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("project_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("contact_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("company_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
        ],
        request=AffiliationChangeSerializer,
        responses={200: AffiliationStateSerializer, 400: list[str], 401: DirectoryErrorSerializer,
                   403: DirectoryErrorSerializer, 409: DirectoryErrorSerializer},
    )(put)


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class DirectoryAccessView(_DirectoryView):
    """GET the signed-in actor's current directory actions in this project (UI affordances only)."""

    def get(self, request, tenant_id, project_id):
        self.reject_query(request)
        access = self.scoped_read(request, get_directory_access, tenant_id=tenant_id, project_id=project_id)
        return Response(DirectoryAccessSerializer(access).data)

    get = extend_schema(
        tags=["crm"],
        operation_id="crm_directory_access",
        parameters=[
            OpenApiParameter("tenant_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("project_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
        ],
        responses={200: DirectoryAccessSerializer, 400: list[str], 401: DirectoryErrorSerializer,
                   403: DirectoryErrorSerializer},
    )(get)


class RestrictionStateSerializer(serializers.Serializer):
    state = serializers.ChoiceField(choices=("set", "clear", "unknown"))
    revision = serializers.IntegerField(min_value=0, help_text="The flag's revision; a release names it exactly.")


class RestrictionReleaseSerializer(serializers.Serializer):
    commandId = serializers.UUIDField()
    expectedRevision = serializers.IntegerField(min_value=1)
    evidence = serializers.CharField(max_length=10_000)

    def to_internal_value(self, data):
        if not hasattr(data, "keys") or set(data.keys()) - set(self.fields):
            raise serializers.ValidationError({"non_field_errors": ["Unexpected release field."]})
        if type(data.get("expectedRevision")) is not int:
            raise serializers.ValidationError({"expectedRevision": ["An integer revision is required."]})
        return super().to_internal_value(data)


def _restrictions_body(result):
    return ContactRestrictionsSerializer({
        "contact_id": result.contact_id,
        "do_not_contact_state": {"state": result.do_not_contact, "revision": result.do_not_contact_revision},
        "do_not_follow_up_state": {"state": result.do_not_follow_up, "revision": result.do_not_follow_up_revision},
    }).data


class ContactRestrictionsSerializer(serializers.Serializer):
    contactId = serializers.UUIDField(source="contact_id")
    doNotContact = RestrictionStateSerializer(source="do_not_contact_state")
    doNotFollowUp = RestrictionStateSerializer(source="do_not_follow_up_state")


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class DirectoryRestrictionsView(_DirectoryView):
    """GET both suppression flags of one contact visible in this project. Reasons stay private."""

    def get(self, request, tenant_id, project_id, record_id):
        self.reject_query(request)
        result = self.scoped_read(request, read_restrictions, tenant_id=tenant_id, project_id=project_id,
                                  contact_id=record_id)
        return Response(_restrictions_body(result))

    get = extend_schema(
        tags=["crm"],
        operation_id="crm_directory_restrictions",
        parameters=[
            OpenApiParameter("tenant_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("project_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("record_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
        ],
        responses={200: ContactRestrictionsSerializer, 400: list[str], 401: DirectoryErrorSerializer,
                   403: DirectoryErrorSerializer},
    )(get)


RELEASE_FLAGS = {"do-not-contact": "contact", "do-not-follow-up": "followup"}


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class DirectoryRestrictionReleaseView(_DirectoryView):
    """POST a reviewed release of one flag at its exact revision, with written evidence. Policy authority only."""

    def post(self, request, tenant_id, project_id, record_id, flag):
        self.reject_query(request)
        if flag not in RELEASE_FLAGS:
            raise ValidationError("Unknown restriction.")
        incoming = RestrictionReleaseSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        values = incoming.validated_data
        auth, raw, actor_id = self.current_session(request)
        try:
            with transaction.atomic(using=ALIAS):
                result = release_restriction(
                    actor_id=actor_id, tenant_id=tenant_id, project_id=project_id, contact_id=record_id,
                    flag=RELEASE_FLAGS[flag], expected_revision=values["expectedRevision"],
                    evidence=values["evidence"], command_id=values["commandId"])
                self.verify_session(auth, raw, actor_id)
        except AccessUnavailable:
            raise PermissionDenied("Directory unavailable.") from None
        except CommandConflict:
            return Response({"detail": "Command already used with different input."}, status=409)
        except VersionConflict:
            return Response({"detail": "Restriction changed; reload before releasing."}, status=409)
        except ReleaseRefused:
            return Response({"detail": "This restriction cannot be released now: it is not set, its source still "
                                       "blocks it, or it is held for review."}, status=409)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return Response(_restrictions_body(result))

    post = extend_schema(
        tags=["crm"],
        operation_id="crm_directory_restriction_release",
        parameters=[
            OpenApiParameter("tenant_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("project_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("record_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("flag", OpenApiTypes.STR, OpenApiParameter.PATH, enum=tuple(RELEASE_FLAGS)),
        ],
        request=RestrictionReleaseSerializer,
        responses={200: ContactRestrictionsSerializer, 400: list[str], 401: DirectoryErrorSerializer,
                   403: DirectoryErrorSerializer, 409: DirectoryErrorSerializer},
    )(post)



class ChannelSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=("email", "phone"))
    value = serializers.CharField()
    resolved = serializers.BooleanField(help_text="An email always; a phone only as an explicit international number.")
    revision = serializers.IntegerField(min_value=1)


class ContactChannelsSerializer(serializers.Serializer):
    contactId = serializers.UUIDField(source="contact_id")
    items = ChannelSerializer(many=True)
    doNotContact = serializers.BooleanField(source="do_not_contact")
    mayChange = serializers.BooleanField(source="may_change")
    mayContactAgain = serializers.BooleanField(source="may_contact_again")


class _StrictSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if not hasattr(data, "keys") or set(data.keys()) - set(self.fields):
            raise serializers.ValidationError({"non_field_errors": ["Unexpected field."]})
        return super().to_internal_value(data)


class ChannelAddSerializer(_StrictSerializer):
    commandId = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=("email", "phone"))
    value = serializers.CharField(max_length=320)


class ChannelRetireSerializer(_StrictSerializer):
    commandId = serializers.UUIDField()
    expectedRevision = serializers.IntegerField(min_value=1)

    def to_internal_value(self, data):
        if hasattr(data, "get") and type(data.get("expectedRevision")) is not int:
            raise serializers.ValidationError({"expectedRevision": ["An integer revision is required."]})
        return super().to_internal_value(data)


def _channel_command(view, request, command, **arguments):
    auth, raw, actor_id = view.current_session(request)
    try:
        with transaction.atomic(using=ALIAS):
            result = command(actor_id=actor_id, **arguments)
            view.verify_session(auth, raw, actor_id)
    except AccessUnavailable:
        raise PermissionDenied("Directory unavailable.") from None
    except CommandConflict:
        return Response({"detail": "Command already used with different input."}, status=409)
    except VersionConflict:
        return Response({"detail": "Channel changed; reload before retiring."}, status=409)
    except MarkStays:
        return Response({"detail": "This mark is not yours to take back.", "reason": "not_yours"}, status=422)
    except DuplicateChannel:
        return Response({"detail": "This contact already has this channel here."}, status=409)
    except ValueError as exc:
        raise ValidationError(str(exc)) from None
    return Response(ContactChannelsSerializer(result).data)


_CHANNEL_PATH = [
    OpenApiParameter("tenant_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
    OpenApiParameter("project_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
    OpenApiParameter("record_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
]


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class DirectoryChannelsView(_DirectoryView):
    """GET a contact's email and phone channels in this project, or POST one new channel (channel steward)."""

    def get(self, request, tenant_id, project_id, record_id):
        self.reject_query(request)
        result = self.scoped_read(request, read_channels, tenant_id=tenant_id, project_id=project_id,
                                  contact_id=record_id)
        return Response(ContactChannelsSerializer(result).data)

    def post(self, request, tenant_id, project_id, record_id):
        self.reject_query(request)
        incoming = ChannelAddSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        values = incoming.validated_data
        return _channel_command(self, request, add_channel, tenant_id=tenant_id, project_id=project_id,
                                contact_id=record_id, kind=values["kind"], value=values["value"],
                                command_id=values["commandId"])

    get = extend_schema(
        tags=["crm"], operation_id="crm_directory_channels", parameters=_CHANNEL_PATH,
        responses={200: ContactChannelsSerializer, 400: list[str], 401: DirectoryErrorSerializer,
                   403: DirectoryErrorSerializer},
    )(get)
    post = extend_schema(
        tags=["crm"], operation_id="crm_directory_channel_add", parameters=_CHANNEL_PATH,
        request=ChannelAddSerializer,
        responses={200: ContactChannelsSerializer, 400: list[str], 401: DirectoryErrorSerializer,
                   403: DirectoryErrorSerializer, 409: DirectoryErrorSerializer},
    )(post)


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class DirectoryChannelRetireView(_DirectoryView):
    """POST: retire one channel at its exact revision (channel steward)."""

    def post(self, request, tenant_id, project_id, record_id, channel_id):
        self.reject_query(request)
        incoming = ChannelRetireSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        values = incoming.validated_data
        return _channel_command(self, request, retire_channel, tenant_id=tenant_id, project_id=project_id,
                                contact_id=record_id, channel_id=channel_id,
                                expected_revision=values["expectedRevision"], command_id=values["commandId"])

    post = extend_schema(
        tags=["crm"], operation_id="crm_directory_channel_retire",
        parameters=[*_CHANNEL_PATH, OpenApiParameter("channel_id", OpenApiTypes.UUID, OpenApiParameter.PATH)],
        request=ChannelRetireSerializer,
        responses={200: ContactChannelsSerializer, 400: list[str], 401: DirectoryErrorSerializer,
                   403: DirectoryErrorSerializer, 409: DirectoryErrorSerializer},
    )(post)


class ContactMarkSerializer(_StrictSerializer):
    commandId = serializers.UUIDField()
    blocked = serializers.BooleanField()


class ContactMarkRefusalSerializer(serializers.Serializer):
    detail = serializers.CharField()
    reason = serializers.ChoiceField(choices=("not_yours",))


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class DirectoryContactMarkView(_DirectoryView):
    """POST: "do not contact" set by hand, or one's own mark taken back."""

    def post(self, request, tenant_id, project_id, record_id):
        self.reject_query(request)
        incoming = ContactMarkSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        if type(request.data["blocked"]) is not bool:
            raise ValidationError("A true or false state is required.")
        return _channel_command(self, request, mark_contact, tenant_id=tenant_id, project_id=project_id, contact_id=record_id,
                                blocked=incoming.validated_data["blocked"], command_id=incoming.validated_data["commandId"])

    post = extend_schema(
        tags=["crm"], operation_id="crm_directory_contact_mark", parameters=_CHANNEL_PATH, request=ContactMarkSerializer,
        responses={200: ContactChannelsSerializer, 400: list[str], 401: DirectoryErrorSerializer, 403: DirectoryErrorSerializer,
                   409: DirectoryErrorSerializer, 422: ContactMarkRefusalSerializer},
    )(post)


# Notes -------------------------------------------------------------------------------

class NoteSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    text = serializers.CharField()
    author = serializers.CharField(allow_blank=True)
    mine = serializers.BooleanField()
    createdAt = serializers.DateTimeField(source="created_at")


class NotesSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=Note.Kind.values)
    recordId = serializers.UUIDField(source="record_id")
    items = NoteSerializer(many=True)
    truncated = serializers.BooleanField()
    mayChange = serializers.BooleanField(source="may_change")


class NoteAddSerializer(_StrictSerializer):
    commandId = serializers.UUIDField()
    text = serializers.CharField(max_length=TEXT_LIMIT)


class NotePresenceSerializer(_StrictSerializer):
    present = serializers.BooleanField()


_NOTE_PATH = [OpenApiParameter(name, OpenApiTypes.UUID, OpenApiParameter.PATH) for name in ("tenant_id", "project_id", "record_id")] + [
    OpenApiParameter("kind", OpenApiTypes.STR, OpenApiParameter.PATH, enum=Note.Kind.values)]
_NOTE_ANSWERS = {200: NotesSerializer, 400: list[str], 401: DirectoryErrorSerializer, 403: DirectoryErrorSerializer}


def _note_command(view, request, command, **arguments):
    auth, raw, actor_id = view.current_session(request)
    try:
        with transaction.atomic(using=ALIAS):
            result = command(actor_id=actor_id, **arguments)
            view.verify_session(auth, raw, actor_id)
    except AccessUnavailable:
        raise PermissionDenied("Notes unavailable.") from None
    except CommandConflict:
        return Response({"detail": "Command already used with different input."}, status=409)
    except ValueError as exc:
        raise ValidationError(str(exc)) from None
    return Response(NotesSerializer(result).data)


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class NotesView(_DirectoryView):
    """GET the notes beside one record of this project, newest first, or POST one more."""

    def get(self, request, tenant_id, project_id, kind, record_id):
        self.reject_query(request)
        try:
            result = self.scoped_read(request, read_notes, tenant_id=tenant_id, project_id=project_id, kind=kind, record_id=record_id)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return Response(NotesSerializer(result).data)

    get = extend_schema(tags=["crm"], operation_id="crm_notes", parameters=_NOTE_PATH, responses=_NOTE_ANSWERS)(get)

    def post(self, request, tenant_id, project_id, kind, record_id):
        self.reject_query(request)
        incoming = NoteAddSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        return _note_command(self, request, add_note, tenant_id=tenant_id, project_id=project_id, kind=kind, record_id=record_id,
                             text=incoming.validated_data["text"], command_id=incoming.validated_data["commandId"])

    post = extend_schema(tags=["crm"], operation_id="crm_note_add", parameters=_NOTE_PATH, request=NoteAddSerializer,
                         responses=_NOTE_ANSWERS | {409: DirectoryErrorSerializer})(post)


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class NotePresenceView(_DirectoryView):
    """POST: take one note off, or bring it back."""

    def post(self, request, tenant_id, project_id, kind, record_id, note_id):
        self.reject_query(request)
        incoming = NotePresenceSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        return _note_command(self, request, set_note_present, tenant_id=tenant_id, project_id=project_id, kind=kind, record_id=record_id,
                             note_id=note_id, present=incoming.validated_data["present"])

    post = extend_schema(tags=["crm"], operation_id="crm_note_presence", request=NotePresenceSerializer, responses=_NOTE_ANSWERS,
                         parameters=[*_NOTE_PATH, OpenApiParameter("note_id", OpenApiTypes.UUID, OpenApiParameter.PATH)])(post)
