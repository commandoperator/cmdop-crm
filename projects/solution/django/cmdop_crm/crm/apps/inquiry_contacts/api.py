"""Authenticated, read-only projections for one inquiry: its linked contact and its exact unsent reply."""
from django_cfg.modules.django_generator.openapi.spectacular.schema import PathBasedAutoSchema
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, PolymorphicProxySerializer, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from cmdop_crm.communications.source_api import (
    DraftPreviewSerializer, MailAccessErrorSerializer, MailAuthenticationErrorSerializer,
    SelectedDraftPreviewView, _InboxReadView, _InboxResponseSerializer,
)
from .services import read_selected_contact


class InquiryContactCardSerializer(_InboxResponseSerializer):
    id = serializers.UUIDField()
    name = serializers.CharField(max_length=255)


class ReadyInquiryContactSerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    state = serializers.ChoiceField(choices=("ready",))
    contact = InquiryContactCardSerializer()


class UnavailableInquiryContactSerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    state = serializers.ChoiceField(choices=("unavailable",))


class SelectedInquiryContactView(_InboxReadView):
    def get(self, request, tenant_id, project_id, source_id):
        snapshot = self.local_reader(request, read_selected_contact, tenant_id, project_id, source_id)
        result = snapshot()
        serializer = ReadyInquiryContactSerializer if result["state"] == "ready" else UnavailableInquiryContactSerializer
        return Response(serializer(result).data)

    get.schema = PathBasedAutoSchema()
    get = extend_schema(
        tags=["crm"],
        operation_id="crm_selected_inquiry_contact",
        responses={
            200: PolymorphicProxySerializer(
                component_name="SelectedInquiryContactResponse", resource_type_field_name="state",
                serializers={"ready": ReadyInquiryContactSerializer, "unavailable": UnavailableInquiryContactSerializer},
            ),
            400: list[str], 401: MailAuthenticationErrorSerializer,
            403: MailAccessErrorSerializer, 406: MailAccessErrorSerializer,
        },
    )(get)


# Schema-only: the service returns the dict itself. The single-value states are named in
# api.settings.config (enum_name_overrides), so the generated client has no hashed enum names.
class ReadyInquiryDraftSerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    state = serializers.ChoiceField(choices=("ready",))
    draft = DraftPreviewSerializer()


class UnavailableInquiryDraftSerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    state = serializers.ChoiceField(choices=("unavailable",))


class SelectedInquiryDraftView(SelectedDraftPreviewView):
    """The exact unsent reply of one inquiry, read-only, in the CRM workspace.

    The communications service checks current Review authority, the source context and the pinned
    revision under the tenant lock; this host only gives it the CRM route and generated operation.
    """

    def get(self, request, tenant_id, project_id, source_id):
        return SelectedDraftPreviewView.get(self, request, tenant_id, project_id, source_id)

    get.schema = PathBasedAutoSchema()
    get = extend_schema(
        tags=["crm"],
        operation_id="crm_selected_inquiry_draft",
        parameters=[OpenApiParameter("revision_id", OpenApiTypes.UUID, OpenApiParameter.QUERY,
                                     pattern=r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$",
                                     description="Require this exact current revision, in canonical UUID format.")],
        responses={
            200: PolymorphicProxySerializer(
                component_name="SelectedInquiryDraftResponse", resource_type_field_name="state",
                serializers={"ready": ReadyInquiryDraftSerializer, "unavailable": UnavailableInquiryDraftSerializer}),
            400: list[str], 401: MailAuthenticationErrorSerializer,
            403: MailAccessErrorSerializer, 406: MailAccessErrorSerializer,
        },
    )(get)
