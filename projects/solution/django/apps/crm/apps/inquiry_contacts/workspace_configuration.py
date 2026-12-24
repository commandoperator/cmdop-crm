"""The workspace configuration read, outside the live URL and OpenAPI lists."""

from rest_framework import serializers
from rest_framework.exceptions import APIException, PermissionDenied
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from apps.access.services import AccessUnavailable
from apps.communications.registry import MailUnavailable
from apps.crm.apps.sales.reads import get_sales_access, read_schema
from apps.crm.apps.sales.settings_api import (
    SchemaBrandSerializer, SchemaChangeSerializer, SchemaChoiceSerializer, SchemaPipelineSerializer,
    SchemaSourceSerializer, SchemaStageSerializer,
)

from .workspace import read_workspace_inbox_access
from .workspace_api import _WorkspaceReadView

MAX_RESPONSE_BYTES = 256 * 1024


class _Unavailable(APIException):
    status_code = 503
    default_detail = "Settings unavailable."


class _VisibleFields:
    """Select the approved subset before serialization, including for future engine fields."""

    def get_fields(self):
        fields = super().get_fields()
        return {key: fields[key] for key in self.visible}


class SettingsStageSerializer(_VisibleFields, SchemaStageSerializer):
    visible = ("key", "name", "outcome", "weight", "ownerOnly", "archived", "deals")


class SettingsPipelineSerializer(_VisibleFields, SchemaPipelineSerializer):
    visible = ("key", "name", "stages")
    stages = SettingsStageSerializer(many=True)


class SettingsChoiceSerializer(_VisibleFields, SchemaChoiceSerializer):
    visible = ("field", "key", "label", "enabled")


class SettingsBrandSerializer(_VisibleFields, SchemaBrandSerializer):
    # No exact MailSettingsGrant.routing_read for this brand in this read.
    visible = ("key", "name")


class SettingsSourceSerializer(_VisibleFields, SchemaSourceSerializer):
    visible = ("key", "name", "brand", "sender", "replies", "autopilot", "enabled", "excludedMarkets", "pipelineKey")

    def to_representation(self, instance):
        # Validate the JSON value before DRF can coerce a nested object to a display string.
        markets = instance.excluded_markets
        if type(markets) is not list or len(markets) > 128:
            raise _Unavailable()
        for name in markets:
            # The Web limit is 120 Unicode code points per single-line name.
            if (type(name) is not str or not name.strip() or len(name) > 120
                    or any(ord(char) < 32 or ord(char) == 127 for char in name)):
                raise _Unavailable()
        return super().to_representation(instance)


# A change contains free-form JSON in storage. Only known pairs for that row type can leave Django.
_HISTORY = {
    "stage": {"name": str, "weight": int, "owner_only": bool, "archived": bool, "outcome": str},
    "pipeline": {"name": str, "order": list},
    "choice": {"label": str, "enabled": bool, "position": int},
    "brand": {"name": str},
    "source": {"name": str, "sender": str, "replies": str, "autopilot": bool, "enabled": bool, "position": int},
}


def _visible_value(value, kind):
    return type(value) is kind and (kind is not list or all(type(key) is str for key in value))


class SettingsChangeSerializer(_VisibleFields, SchemaChangeSerializer):
    visible = ("id", "at", "who", "by", "subject", "key", "created", "changes", "undone")
    who = serializers.SerializerMethodField()
    changes = serializers.SerializerMethodField()

    @staticmethod
    def get_who(row) -> str:
        return "Team member" if not row.who or "@" in row.who else row.who

    @staticmethod
    def get_changes(row) -> dict:
        fields = _HISTORY.get(row.subject)
        if fields is None or type(row.changes) is not dict:
            raise _Unavailable()
        result = {}
        for field, kind in fields.items():
            if field not in row.changes:
                continue
            pair = row.changes[field]
            if type(pair) is not list or len(pair) != 2:
                raise _Unavailable()
            before, after = pair
            if (before is not None and not _visible_value(before, kind)) or not _visible_value(after, kind):
                raise _Unavailable()
            result[field] = pair
        return result


class SettingsConfigurationSerializer(serializers.Serializer):
    pipelines = SettingsPipelineSerializer(many=True)
    choices = SettingsChoiceSerializer(many=True)
    brands = SettingsBrandSerializer(many=True)
    sources = SettingsSourceSerializer(many=True)
    changes = SettingsChangeSerializer(many=True)


class WorkspaceConfigurationSerializer(serializers.Serializer):
    tenantId = serializers.UUIDField()
    projectId = serializers.UUIDField()
    viewerId = serializers.CharField()
    schema = SettingsConfigurationSerializer()


def _read_configuration(*, user_id, tenant_id, project_id):
    """The workspace view holds the tenant and account locks through the final JWT check."""
    workspace = dict(user_id=user_id, tenant_id=tenant_id, project_id=project_id)
    scope = dict(actor_id=user_id, tenant_id=tenant_id, project_id=project_id)
    try:
        before = read_workspace_inbox_access(**workspace)
        # read_schema checks the project's read grant before reading any configuration.
        configuration = read_schema(**scope)
        payload = WorkspaceConfigurationSerializer({
            "tenantId": tenant_id, "projectId": project_id, "viewerId": user_id, "schema": configuration,
        }).data
        get_sales_access(**scope)
        if before != read_workspace_inbox_access(**workspace):
            return None
    except (AccessUnavailable, MailUnavailable):
        # Finish the workspace session check inside the transaction, even on a rejected read.
        return None
    if len(JSONRenderer().render(payload)) > MAX_RESPONSE_BYTES:
        raise _Unavailable()
    return payload


class WorkspaceConfigurationView(_WorkspaceReadView):
    """GET only. No request-supplied actor, history cursor or filters."""

    def get(self, request, tenant_id, project_id):
        data = self.verified_read(request, _read_configuration, tenant_id=tenant_id, project_id=project_id)
        if data is None:
            raise PermissionDenied("Settings unavailable.")
        return Response(data)
