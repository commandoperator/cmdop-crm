"""Private Web workspace API and PostgreSQL readiness on the production backend."""
from importlib import import_module

from django.apps import apps
from django.conf import settings
from django.db import connection
from django.http import JsonResponse
from django.urls import URLPattern, path
from django.urls.resolvers import RoutePattern
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from api.settings.deploy import current
from api.rc_urls import prefix, read_only, urlpatterns as workspace_patterns
from apps.communications.review_host_config import ReviewHostConfig


@require_GET
@never_cache
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        return JsonResponse({"ok": cursor.fetchone() == (1,)})


def sales_patterns():
    """Only for a deployment with `Deploy.sales`: the reviewed Sales reads and its consumer's own reads.

    The only writes: a person's mark on a lead (`Deploy.lead_marks`), and a lead made a contact and a deal or joined to an open one, with the undo (`Deploy.lead_convert`),
    and a deal's stage, the undo of a move and its next day (`Deploy.deal_moves`).
    """
    if not apps.is_installed("apps.crm.apps.sales"):
        return []
    from apps.crm.apps.inquiry_contacts.workspace_configuration import WorkspaceConfigurationView
    from apps.crm.apps.sales import api

    project = prefix + "projects/<uuid:project_id>/"
    sales = project + "sales/"
    found = [path(sales + tail, view.as_view(**read_only)) for tail, view in (
        ("access/", api.SalesAccessView), ("leads/", api.LeadCollectionView), ("leads/<uuid:lead_id>/", api.LeadDetailView),
        ("board/", api.BoardView), ("deals/<uuid:deal_id>/", api.DealDetailView),
        ("schema/", WorkspaceConfigurationView),
    )]
    if current().lead_marks:
        found.append(path(sales + "leads/<uuid:lead_id>/status/",
                          api.LeadMarkView.as_view(http_method_names=["post"])))
    if current().lead_convert:
        found += [path(sales + "leads/<uuid:lead_id>/convert/", api.LeadConvertView.as_view(http_method_names=["post"])),
                  path(sales + "leads/<uuid:lead_id>/attach/", api.LeadAttachView.as_view(http_method_names=["post"])),
                  path(sales + "leads/<uuid:lead_id>/convert/undo/", api.LeadUnconvertView.as_view(http_method_names=["post"]))]
    if current().deal_moves:
        deal = sales + "deals/<uuid:deal_id>/"
        found += [path(deal + "stage/", api.DealStageView.as_view(http_method_names=["post"])),
                  path(deal + "stage-changes/<int:change_id>/undo/", api.DealStageUndoView.as_view(http_method_names=["post"])),
                  path(deal + "follow-up/", api.DealFollowUpView.as_view(http_method_names=["put"]))]
    for config in apps.get_app_configs():
        consumer, module = getattr(config, "consumer_id", None), getattr(config, "ext_urls", None)
        if not consumer or not module:
            continue
        for item in import_module(module).urlpatterns:
            if type(item) is not URLPattern or type(item.pattern) is not RoutePattern:
                raise RuntimeError("A consumer's production routes are plain path() entries")
            found.append(path(f"{project}ext/{consumer}/{item.pattern}", require_GET(item.callback), item.default_args,
                              name=item.name))
    return found


def assistant_patterns():
    """Only for a deployment with `Deploy.assistant`: the panel's reads and commands, and the worker's internal paths."""
    if not apps.is_installed("apps.crm.apps.assistant"):
        return []
    from apps.crm.apps.assistant import api, worker_http

    root = prefix + "projects/<uuid:project_id>/assistant/"
    return [
        path(root + "access/", api.AssistantAccessView.as_view(**read_only)),
        path(root + "threads/", api.AssistantThreadsView.as_view(http_method_names=["get", "post"])),
        path(root + "threads/<uuid:thread_id>/", api.AssistantThreadView.as_view(**read_only)),
        path(root + "runs/<uuid:run_id>/events/", api.AssistantEventsView.as_view(**read_only)),
        path(root + "runs/<uuid:run_id>/stop/", api.AssistantStopView.as_view(http_method_names=["post"])),
        path(root + "runs/<uuid:run_id>/decide/", api.AssistantDecideView.as_view(http_method_names=["post"])),
        path(root + "proposals/<uuid:proposal_id>/", api.AssistantProposalView.as_view(**read_only)),
        *worker_http.urlpatterns,
    ]


def calls_patterns():
    """Only for a deployment with `Deploy.calls`: starting a call, its link, entering and ending it, and the guest's join by a personal link.

    Who a guest is in People, recordings and the media server's own events are not served here.
    """
    if not apps.is_installed("apps.calls"):
        return []
    from apps.calls import api

    calls = prefix + "projects/<uuid:project_id>/calls/"
    room, post = calls + "rooms/<uuid:room_id>/", {"http_method_names": ["post"]}
    return [
        path(calls + "access/", api.CallAccessView.as_view(**read_only)),
        path(calls + "list/", api.CallListView.as_view(**read_only)),
        path(calls + "rooms/", api.RoomCollectionView.as_view(**post)),
        path(room, api.CallDetailView.as_view(**read_only)),
        path(room + "enter/", api.RoomEnterView.as_view(**post)),
        path(room + "release-seat/", api.RoomReleaseSeatView.as_view(**post)),
        path(room + "close/", api.RoomCloseView.as_view(**post)),
        path("calls/join/<str:slug>/", api.JoinView.as_view(**post)),
    ]


def reply_patterns():
    """Only where sending is switched on (the protected host file is mounted): opening a reply, its draft, review, confirmation and receipt."""
    config = getattr(settings, "CRM_MAIL_REVIEW_HOST", None)
    if type(config) is not ReviewHostConfig:
        return []
    from apps.communications.review_host import NylasReviewHost, review_urlpatterns
    from apps.crm.apps.inquiry_contacts.api import SelectedInquiryDraftView
    from apps.crm.apps.inquiry_contacts.workspace_api import WorkspaceThreadReplyView

    project = prefix + "projects/<uuid:project_id>/"
    return [
        path(project + "workspace/inbox/threads/<uuid:source_id>/reply/", WorkspaceThreadReplyView.as_view(host=NylasReviewHost(config))),
        path(project + "inquiries/<uuid:source_id>/draft/", SelectedInquiryDraftView.as_view(**read_only)),
        *(path(f"apix/crm/{item.pattern}", item.callback) for item in review_urlpatterns(config)),
    ]


urlpatterns = [path("internal/web-health/", health), *reply_patterns(), *sales_patterns(), *assistant_patterns(), *calls_patterns(), *workspace_patterns]
