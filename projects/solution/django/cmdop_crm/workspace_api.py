"""Resolve the signed-in person's organizations (tenants) and, for a project page, the organization of that project.

`GET cfg/accounts/workspace/` → `{viewerId, tenantId, organizations: [{tenantId, name}], projects: [{projectId, tenantId, name,
mail, sales}], projectsTruncated}`. `projects` are those the person may open, for the project switcher. `tenantId` is set only when
the person belongs to exactly one enabled organization (the single-workspace web). `GET cfg/accounts/workspace/projects/
<uuid>/` sets `tenantId` to that project's organization when the person holds access to it, and answers 403 otherwise;
the organization is never taken from the request. Nothing here grants anything.

`consumer` names the consumer this Django runs (`{id, projectKind, leadLabel}`), or null for a
core-only deployment; the web closes when its own profile names another.
"""
from django.utils.cache import patch_cache_control
from django_cfg.middleware.authentication import JWTAuthenticationWithLastLogin
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from cmdop_crm.access.consumer import deployment_consumer
from cmdop_crm.access.services import AccessUnavailable, member_organizations, project_organization
from cmdop_crm.crm.apps.inquiry_contacts.workspace import list_member_projects


class WorkspaceView(APIView):
    authentication_classes = [JWTAuthenticationWithLastLogin]
    permission_classes = [IsAuthenticated]

    def get(self, request, project_id=None):
        if request.query_params:
            raise PermissionDenied()
        organizations = member_organizations(user_id=request.user.pk)
        if not organizations:
            raise PermissionDenied()
        tenant = str(organizations[0][0]) if len(organizations) == 1 else None
        if project_id is not None:
            try:
                tenant = str(project_organization(user_id=request.user.pk, project_id=project_id))
            except AccessUnavailable:
                raise PermissionDenied() from None
        answer = {
            "tenantId": tenant,
            "viewerId": str(request.user.pk),
            "organizations": [{"tenantId": str(pk), "name": name or ""} for pk, name in organizations],
            "consumer": deployment_consumer(),
        }
        if project_id is None:
            answer["projects"], answer["projectsTruncated"] = list_member_projects(
                user_id=request.user.pk, tenant_ids=[pk for pk, _ in organizations])
        response = Response(answer)
        patch_cache_control(response, private=True, no_store=True)
        return response
