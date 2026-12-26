"""Every route the CRM serves, by name and by part. A project mounts the parts it wants; a view that is listed nowhere is not served.

`web(...)` is the whole Web process, `intake()` the lead intake process. The mail poller and the sender serve no requests.
The paths are those the Web gateway asks for. Health, sign-in and the admin belong to the project.
"""
from importlib import import_module

from django.apps import apps
from django.urls import URLPattern, path
from django.urls.resolvers import RoutePattern
from django.views.decorators.http import require_GET

from cmdop_crm.conf import setting
from cmdop_crm.communications.review_host_config import ReviewHostConfig

prefix = "apix/crm/tenants/<uuid:tenant_id>/"
# Every write of the directory here has its own route at the gateway and its own grant in Django.
read_only = {"http_method_names": ["get"]}


def workspace():
    """What every deployment has: the person's organizations, the Inbox, People and notes."""
    from cmdop_crm.crm.apps.contacts.api import (
        DirectoryAccessView, DirectoryAffiliationView, DirectoryAffiliationsView, DirectoryContactMarkView, DirectoryChannelRetireView, DirectoryChannelsView, DirectoryCollectionView, DirectoryDetailView,
        DirectoryPresenceView, DirectorySearchView, NotePresenceView, NotesView,
    )
    from cmdop_crm.crm.merge_api import PersonDuplicatesView, PersonMergeUndoView, PersonMergeView
    from cmdop_crm.crm.obligations_api import ObligationsView
    from cmdop_crm.crm.apps.inquiry_contacts.workspace_api import (
        MailFileView, WorkspaceThreadFileLinkView, WorkspaceInboxAccessView, WorkspaceInboxInquiriesView, WorkspaceInboxProjectsView, WorkspaceInboxThreadsView,
        WorkspaceInboxThreadsSearchView, WorkspaceInboxThreadView, WorkspaceMailSettingsView, WorkspaceMutedSenderView, WorkspaceSenderMuteView,
        WorkspaceThreadDoneView, WorkspaceThreadSenderView, WorkspaceThreadSnoozeView,
    )
    from cmdop_crm.workspace_api import WorkspaceView

    inbox = prefix + "projects/<uuid:project_id>/workspace/inbox/"
    directory = prefix + "projects/<uuid:project_id>/directory"
    return [
        path("cfg/accounts/workspace/", WorkspaceView.as_view()),
        path("cfg/accounts/workspace/projects/<uuid:project_id>/", WorkspaceView.as_view()),
        path(prefix + "workspace/inbox/projects/", WorkspaceInboxProjectsView.as_view()),
        path(inbox, WorkspaceInboxAccessView.as_view()),
        path(inbox + "inquiries/", WorkspaceInboxInquiriesView.as_view()),
        path(inbox + "threads/", WorkspaceInboxThreadsView.as_view()),
        path(inbox + "threads/<uuid:source_id>/", WorkspaceInboxThreadView.as_view()),
        path(inbox + "threads/search/", WorkspaceInboxThreadsSearchView.as_view()),
        path(inbox + "threads/<uuid:source_id>/done/", WorkspaceThreadDoneView.as_view()),
        path(inbox + "threads/<uuid:source_id>/snooze/", WorkspaceThreadSnoozeView.as_view()),
        path(inbox + "threads/<uuid:source_id>/mute/", WorkspaceSenderMuteView.as_view()),
        path(inbox + "muted/<uuid:muted_id>/", WorkspaceMutedSenderView.as_view()),
        path(inbox + "threads/<uuid:source_id>/sender/", WorkspaceThreadSenderView.as_view()),
        # Files clients send: a one-use link for the files origin, and its redemption there.
        path(inbox + "threads/<uuid:source_id>/files/link/", WorkspaceThreadFileLinkView.as_view()),
        path("apix/crm/files/<str:token>/", MailFileView.as_view()),
        # V2 Settings: the viewer's own mailboxes, read only.
        path(inbox + "settings/", WorkspaceMailSettingsView.as_view()),
        # The accepted desk (ObligationDesk) reads its queue here.
        path(prefix + "projects/<uuid:project_id>/workspace/obligations/", ObligationsView.as_view()),
        path(directory + "-access/", DirectoryAccessView.as_view(**read_only)),
        path(directory + "/<str:kind>/", DirectoryCollectionView.as_view(http_method_names=["get", "post"])),
        path(directory + "/<str:kind>/search/", DirectorySearchView.as_view(http_method_names=["post"])),
        path(directory + "/<str:kind>/<uuid:record_id>/", DirectoryDetailView.as_view(http_method_names=["get", "put"])),
        path(directory + "/<str:kind>/<uuid:record_id>/presence/", DirectoryPresenceView.as_view()),
        path(directory + "/contact/<uuid:record_id>/channels/", DirectoryChannelsView.as_view(http_method_names=["get", "post"])),
        path(directory + "/contact/<uuid:record_id>/channels/<uuid:channel_id>/retire/",
             DirectoryChannelRetireView.as_view(http_method_names=["post"])),
        path(directory + "/contact/<uuid:record_id>/do-not-contact/", DirectoryContactMarkView.as_view(http_method_names=["post"])),
        path(directory + "/contact/<uuid:record_id>/duplicates/", PersonDuplicatesView.as_view()),
        path(directory + "/contact/<uuid:record_id>/merge/<uuid:other_id>/", PersonMergeView.as_view()),
        path(directory + "/contact/<uuid:record_id>/merge/<uuid:other_id>/undo/", PersonMergeUndoView.as_view()),
        path(directory + "/affiliations/<uuid:contact_id>/<uuid:company_id>/", DirectoryAffiliationView.as_view(http_method_names=["put"])),
        path(directory + "/<str:kind>/<uuid:record_id>/affiliations/", DirectoryAffiliationsView.as_view(**read_only)),
        path(prefix + "projects/<uuid:project_id>/notes/<str:kind>/<uuid:record_id>/", NotesView.as_view(http_method_names=["get", "post"])),
        path(prefix + "projects/<uuid:project_id>/notes/<str:kind>/<uuid:record_id>/<uuid:note_id>/presence/",
             NotePresenceView.as_view(http_method_names=["post"])),
    ]


def sales(*, lead_marks=False, lead_convert=False, deal_moves=False):
    """Only where the Sales app is installed: the reviewed Sales reads and its consumer's own reads.

    The only writes: a person's mark on a lead (`lead_marks`), and a lead made a contact and a deal or joined to an open one, with the undo (`lead_convert`),
    and a deal's stage, the undo of a move and its next day (`deal_moves`).
    """
    if not apps.is_installed("cmdop_crm.crm.apps.sales"):
        return []
    from cmdop_crm.crm.apps.inquiry_contacts.workspace_configuration import WorkspaceConfigurationView
    from cmdop_crm.crm.apps.sales import api

    project = prefix + "projects/<uuid:project_id>/"
    root = project + "sales/"
    found = [path(root + tail, view.as_view(**read_only)) for tail, view in (
        ("access/", api.SalesAccessView), ("leads/", api.LeadCollectionView), ("leads/<uuid:lead_id>/", api.LeadDetailView),
        ("board/", api.BoardView), ("deals/<uuid:deal_id>/", api.DealDetailView),
        ("schema/", WorkspaceConfigurationView),
    )]
    if lead_marks:
        found.append(path(root + "leads/<uuid:lead_id>/status/",
                          api.LeadMarkView.as_view(http_method_names=["post"])))
    if lead_convert:
        found += [path(root + "leads/<uuid:lead_id>/convert/", api.LeadConvertView.as_view(http_method_names=["post"])),
                  path(root + "leads/<uuid:lead_id>/attach/", api.LeadAttachView.as_view(http_method_names=["post"])),
                  path(root + "leads/<uuid:lead_id>/convert/undo/", api.LeadUnconvertView.as_view(http_method_names=["post"]))]
    if deal_moves:
        deal = root + "deals/<uuid:deal_id>/"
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


def assistant():
    """Only where the Assistant app is installed: the panel's reads and commands, and the worker's internal paths."""
    if not apps.is_installed("cmdop_crm.crm.apps.assistant"):
        return []
    from cmdop_crm.crm.apps.assistant import api, worker_http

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


def calls():
    """Only where the Calls app is installed: starting a call, its link, entering and ending it, and the guest's join by a personal link.

    Who a guest is in People, recordings and the media server's own events are not served here.
    """
    if not apps.is_installed("cmdop_crm.calls"):
        return []
    from cmdop_crm.calls import api

    root = prefix + "projects/<uuid:project_id>/calls/"
    room, post = root + "rooms/<uuid:room_id>/", {"http_method_names": ["post"]}
    return [
        path(root + "access/", api.CallAccessView.as_view(**read_only)),
        path(root + "list/", api.CallListView.as_view(**read_only)),
        path(root + "rooms/", api.RoomCollectionView.as_view(**post)),
        path(room, api.CallDetailView.as_view(**read_only)),
        path(room + "enter/", api.RoomEnterView.as_view(**post)),
        path(room + "release-seat/", api.RoomReleaseSeatView.as_view(**post)),
        path(room + "close/", api.RoomCloseView.as_view(**post)),
        path("calls/join/<str:slug>/", api.JoinView.as_view(**post)),
    ]


def replies():
    """Only where sending is switched on (the protected host file is mounted): opening a reply, its draft, review, confirmation and receipt."""
    config = setting("CRM_MAIL_REVIEW_HOST")
    if type(config) is not ReviewHostConfig:
        return []
    from cmdop_crm.communications.review_host import NylasReviewHost, review_urlpatterns
    from cmdop_crm.crm.apps.inquiry_contacts.api import SelectedInquiryDraftView
    from cmdop_crm.crm.apps.inquiry_contacts.workspace_api import WorkspaceThreadReplyView

    project = prefix + "projects/<uuid:project_id>/"
    return [
        path(project + "workspace/inbox/threads/<uuid:source_id>/reply/", WorkspaceThreadReplyView.as_view(host=NylasReviewHost(config))),
        path(project + "inquiries/<uuid:source_id>/draft/", SelectedInquiryDraftView.as_view(**read_only)),
        *(path(f"apix/crm/{item.pattern}", item.callback) for item in review_urlpatterns(config)),
    ]


def web(*, lead_marks=False, lead_convert=False, deal_moves=False):
    """The Web process: a part whose app is not installed, or that is not configured, adds nothing."""
    return [*replies(), *sales(lead_marks=lead_marks, lead_convert=lead_convert, deal_moves=deal_moves), *assistant(), *calls(), *workspace()]


def intake():
    """The lead intake process: these three paths and nothing else."""
    from cmdop_crm.crm.apps.sales import intake_http

    return [path("intake/v1/lead", intake_http.lead), path("intake/v1/erase", intake_http.erase),
            path("intake/v1/health", intake_http.health)]


def embedded(found):
    """The same routes under the mount of a host project: `tenants/…` in place of `apix/crm/tenants/…`, `workspace/` in place of
    `cfg/accounts/workspace/`. The host's own paths stay free."""
    def under(route):
        return "workspace/" + tail if (tail := route.removeprefix("cfg/accounts/workspace/")) != route else route.removeprefix("apix/crm/")

    return [path(under(str(item.pattern)), item.callback, item.default_args, name=item.name) for item in found]
