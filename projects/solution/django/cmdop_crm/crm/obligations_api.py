"""HTTP for the desk's obligations read, on the directory view's session and cache contract.

The directory base, not the Sales one: the production backend runs without the Sales app and still serves the desk.
"""
from django.db import transaction
from django.utils import timezone
from django.utils.decorators import method_decorator
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema

from .apps.contacts.api import DirectoryErrorSerializer, _DirectoryView
from cmdop_crm.access.services import ALIAS

from .obligations import COVERAGE, KINDS, read_obligations


class ObligationSourceSerializer(serializers.Serializer):
    id = serializers.CharField()
    kinds = serializers.ListField(child=serializers.ChoiceField(choices=KINDS))
    coverage = serializers.ChoiceField(choices=COVERAGE)
    truncated = serializers.BooleanField()


class ObligationItemSerializer(serializers.Serializer):
    id = serializers.CharField()
    kind = serializers.ChoiceField(choices=KINDS)
    sourceId = serializers.CharField(source="source_id")
    contactId = serializers.UUIDField(source="contact_id", allow_null=True)
    contactName = serializers.CharField(source="contact_name", allow_null=True)
    dealId = serializers.UUIDField(source="deal_id", allow_null=True)
    dealName = serializers.CharField(source="deal_name", allow_null=True)
    dueOn = serializers.DateField(source="due_on", allow_null=True)
    revision = serializers.CharField()


class ObligationsSerializer(serializers.Serializer):
    today = serializers.DateField()
    sources = ObligationSourceSerializer(many=True)
    items = ObligationItemSerializer(many=True)


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class ObligationsView(_DirectoryView):
    http_method_names = ["get"]

    def get(self, request, tenant_id, project_id):
        if set(request.query_params) or any(len(request.query_params.getlist(n)) > 1 for n in request.query_params):
            raise ValidationError("Unexpected query parameter.")
        # Delegated pick: today is the server's configured day until a project carries a time zone.
        result = self.scoped_read(request, read_obligations, tenant_id=tenant_id, project_id=project_id,
                          today=timezone.localdate())
        return Response(ObligationsSerializer(result).data)

    get = extend_schema(
        tags=["crm"], operation_id="crm_workspace_obligations",
        parameters=[OpenApiParameter(n, OpenApiTypes.UUID, OpenApiParameter.PATH) for n in ("tenant_id", "project_id")],
        responses={200: ObligationsSerializer, 400: list[str], 401: DirectoryErrorSerializer,
                   403: DirectoryErrorSerializer},
    )(get)
