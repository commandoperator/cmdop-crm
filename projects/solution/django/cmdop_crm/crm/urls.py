"""Single route owner for the CRM umbrella and its registered children."""
from django.apps import apps
from django.urls import include, path

urlpatterns = []

if apps.is_installed("cmdop_crm.crm.apps.contacts"):
    from .apps.contacts.api import (
        DirectoryAccessView,
        DirectoryAffiliationsView,
        DirectoryAffiliationView,
        DirectoryChannelRetireView,
        DirectoryChannelsView,
        DirectoryCollectionView,
        DirectoryContactMarkView,
        DirectoryDetailView,
        DirectoryPresenceView,
        DirectorySearchView,
        NotePresenceView,
        NotesView,
        DirectoryRestrictionReleaseView,
        DirectoryRestrictionsView,
    )

    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/directory-access/",
        DirectoryAccessView.as_view(), name="crm-directory-access",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/directory/<str:kind>/",
        DirectoryCollectionView.as_view(), name="crm-directory-collection",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/directory/<str:kind>/search/",
        DirectorySearchView.as_view(), name="crm-directory-search",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/directory/<str:kind>/<uuid:record_id>/",
        DirectoryDetailView.as_view(), name="crm-directory-detail",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/directory/<str:kind>/<uuid:record_id>/presence/",
        DirectoryPresenceView.as_view(), name="crm-directory-presence",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/directory/contact/<uuid:record_id>/restrictions/",
        DirectoryRestrictionsView.as_view(), name="crm-directory-restrictions",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/directory/contact/<uuid:record_id>/restrictions/"
        "<str:flag>/release/",
        DirectoryRestrictionReleaseView.as_view(), name="crm-directory-restriction-release",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/notes/<str:kind>/<uuid:record_id>/",
        NotesView.as_view(), name="crm-notes",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/notes/<str:kind>/<uuid:record_id>/<uuid:note_id>/presence/",
        NotePresenceView.as_view(), name="crm-note-presence",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/directory/contact/<uuid:record_id>/channels/",
        DirectoryChannelsView.as_view(), name="crm-directory-channels",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/directory/contact/<uuid:record_id>/channels/"
        "<uuid:channel_id>/retire/",
        DirectoryChannelRetireView.as_view(), name="crm-directory-channel-retire",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/directory/contact/<uuid:record_id>/do-not-contact/",
        DirectoryContactMarkView.as_view(), name="crm-directory-contact-mark",
    ))
    from .merge_api import PersonDuplicatesView, PersonMergeUndoView, PersonMergeView
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/directory/contact/<uuid:record_id>/duplicates/",
        PersonDuplicatesView.as_view(), name="crm-directory-duplicates",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/directory/contact/<uuid:record_id>/merge/<uuid:other_id>/",
        PersonMergeView.as_view(), name="crm-directory-merge",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/directory/contact/<uuid:record_id>/merge/<uuid:other_id>/undo/",
        PersonMergeUndoView.as_view(), name="crm-directory-merge-undo",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/directory/<str:kind>/<uuid:record_id>/affiliations/",
        DirectoryAffiliationsView.as_view(), name="crm-directory-affiliations",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/directory/affiliations/"
        "<uuid:contact_id>/<uuid:company_id>/",
        DirectoryAffiliationView.as_view(), name="crm-directory-affiliation",
    ))

if apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts"):
    from .apps.inquiry_contacts.api import SelectedInquiryContactView, SelectedInquiryDraftView
    from .apps.inquiry_contacts.workspace_api import (
        MailFileView,
        WorkspaceInboxAccessView,
        WorkspaceInboxInquiriesView,
        WorkspaceInboxProjectsView,
        WorkspaceInboxThreadsView,
        WorkspaceInboxThreadView,
        WorkspaceMailSettingsView,
        WorkspaceThreadFileLinkView,
        WorkspaceInboxThreadsSearchView,
        WorkspaceMutedSenderView,
        WorkspaceSenderMuteView,
        WorkspaceThreadDoneView,
        WorkspaceThreadSenderView,
        WorkspaceThreadSnoozeView,
    )

    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/workspace/inbox/projects/",
        WorkspaceInboxProjectsView.as_view(), name="crm-workspace-inbox-projects",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/workspace/inbox/",
        WorkspaceInboxAccessView.as_view(), name="crm-workspace-inbox-access",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/workspace/inbox/inquiries/",
        WorkspaceInboxInquiriesView.as_view(), name="crm-workspace-inbox-inquiries",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/workspace/inbox/threads/",
        WorkspaceInboxThreadsView.as_view(), name="crm-workspace-inbox-threads",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/workspace/inbox/threads/<uuid:source_id>/",
        WorkspaceInboxThreadView.as_view(), name="crm-workspace-inbox-thread",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/workspace/inbox/threads/search/",
        WorkspaceInboxThreadsSearchView.as_view(), name="crm-workspace-inbox-threads-search",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/workspace/inbox/threads/<uuid:source_id>/done/",
        WorkspaceThreadDoneView.as_view(), name="crm-workspace-inbox-thread-done",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/workspace/inbox/threads/<uuid:source_id>/snooze/",
        WorkspaceThreadSnoozeView.as_view(), name="crm-workspace-inbox-thread-snooze",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/workspace/inbox/threads/<uuid:source_id>/mute/",
        WorkspaceSenderMuteView.as_view(), name="crm-workspace-inbox-sender-mute",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/workspace/inbox/muted/<uuid:muted_id>/",
        WorkspaceMutedSenderView.as_view(), name="crm-workspace-inbox-sender-unmute",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/workspace/inbox/threads/<uuid:source_id>/sender/",
        WorkspaceThreadSenderView.as_view(), name="crm-workspace-inbox-thread-sender",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/workspace/inbox/threads/<uuid:source_id>/files/link/",
        WorkspaceThreadFileLinkView.as_view(), name="crm-workspace-inbox-thread-file-link",
    ))
    # For the files origin only: its service secret, then a one-use link.
    urlpatterns.append(path("files/<str:token>/", MailFileView.as_view(), name="crm-mail-file"))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/workspace/inbox/settings/",
        WorkspaceMailSettingsView.as_view(), name="crm-workspace-mail-settings",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/inquiries/<uuid:source_id>/contact/",
        SelectedInquiryContactView.as_view(), name="crm-selected-inquiry-contact",
    ))
    urlpatterns.append(path(
        "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/inquiries/<uuid:source_id>/draft/",
        SelectedInquiryDraftView.as_view(), name="crm-selected-inquiry-draft",
    ))
    # Review, confirmation and receipt exist only on a qualified host (typed setting CRM_MAIL_REVIEW_HOST).
    from cmdop_crm.communications.review_host import mounted_review_urlpatterns
    _review = mounted_review_urlpatterns()
    if _review:
        from django.conf import settings
        from cmdop_crm.communications.review_host import NylasReviewHost
        from .apps.inquiry_contacts.workspace_api import WorkspaceThreadReplyView
        urlpatterns.append(path(
            "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/workspace/inbox/threads/<uuid:source_id>/reply/",
            WorkspaceThreadReplyView.as_view(host=NylasReviewHost(settings.CRM_MAIL_REVIEW_HOST)),
            name="crm-workspace-inbox-thread-reply",
        ))
    urlpatterns += _review

if apps.is_installed("cmdop_crm.crm.apps.sales"):
    from .obligations_api import ObligationsView
    from .apps.sales.api import (
        BoardView,
        DealDetailView,
        DealFollowUpView,
        DealStageUndoView,
        DealStageView,
        DealTableView,
        LeadCollectionView,
        LeadAttachView,
        LeadConvertView,
        LeadUnconvertView,
        LeadDetailView,
        LeadStatusView,
        SalesAccessView,
    )

    _sales = "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/sales/"
    urlpatterns += [
        path(_sales + "access/", SalesAccessView.as_view(), name="crm-sales-access"),
        path(_sales + "leads/", LeadCollectionView.as_view(), name="crm-sales-leads"),
        path(_sales + "leads/<uuid:lead_id>/", LeadDetailView.as_view(), name="crm-sales-lead"),
        path(_sales + "leads/<uuid:lead_id>/status/", LeadStatusView.as_view(), name="crm-sales-lead-status"),
        path(_sales + "leads/<uuid:lead_id>/convert/", LeadConvertView.as_view(), name="crm-sales-lead-convert"),
        path(_sales + "leads/<uuid:lead_id>/attach/", LeadAttachView.as_view(), name="crm-sales-lead-attach"),
        path(_sales + "leads/<uuid:lead_id>/convert/undo/", LeadUnconvertView.as_view(), name="crm-sales-lead-unconvert"),
        path(_sales + "board/", BoardView.as_view(), name="crm-sales-board"),
        path(_sales + "deals/", DealTableView.as_view(), name="crm-sales-deals"),
        path(_sales + "deals/<uuid:deal_id>/", DealDetailView.as_view(), name="crm-sales-deal"),
        path(_sales + "deals/<uuid:deal_id>/stage/", DealStageView.as_view(), name="crm-sales-deal-stage"),
        path(_sales + "deals/<uuid:deal_id>/stage-changes/<int:change_id>/undo/", DealStageUndoView.as_view(),
             name="crm-sales-deal-stage-undo"),
        path(_sales + "deals/<uuid:deal_id>/follow-up/", DealFollowUpView.as_view(), name="crm-sales-deal-follow-up"),
        path("tenants/<uuid:tenant_id>/projects/<uuid:project_id>/workspace/obligations/", ObligationsView.as_view(),
             name="crm-workspace-obligations"),
    ]

if apps.is_installed("cmdop_crm.crm.apps.assistant"):
    from .apps.assistant.api import (
        AssistantAccessView,
        AssistantDecideView,
        AssistantEventsView,
        AssistantProposalView,
        AssistantStopView,
        AssistantThreadsView,
        AssistantThreadView,
    )

    from .apps.assistant.mcp import mcp_view

    _assistant = "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/assistant/"
    urlpatterns += [
        path(_assistant + "access/", AssistantAccessView.as_view(), name="crm-assistant-access"),
        path(_assistant + "threads/", AssistantThreadsView.as_view(), name="crm-assistant-threads"),
        path(_assistant + "threads/<uuid:thread_id>/", AssistantThreadView.as_view(), name="crm-assistant-thread"),
        path(_assistant + "runs/<uuid:run_id>/events/", AssistantEventsView.as_view(), name="crm-assistant-events"),
        path(_assistant + "runs/<uuid:run_id>/stop/", AssistantStopView.as_view(), name="crm-assistant-stop"),
        path(_assistant + "runs/<uuid:run_id>/decide/", AssistantDecideView.as_view(), name="crm-assistant-decide"),
        path(_assistant + "proposals/<uuid:proposal_id>/", AssistantProposalView.as_view(),
             name="crm-assistant-proposal"),
        # The runner's CLI only, with its run's key; not part of the Web client and never routed through the gateway.
        path("assistant/mcp/", mcp_view, name="crm-assistant-mcp"),
    ]


if apps.is_installed("cmdop_crm.calls"):
    from cmdop_crm.calls import api as _calls_api

    _calls = "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/calls/"
    # The staff's part that the Web page uses. The guest's join and the media server's events are no part of the Web client.
    urlpatterns += [
        path(_calls + "access/", _calls_api.CallAccessView.as_view(), name="crm-calls-page-access"),
        path(_calls + "list/", _calls_api.CallListView.as_view(), name="crm-calls-page-list"),
        path(_calls + "rooms/", _calls_api.RoomCollectionView.as_view(), name="crm-calls-page-start"),
        path(_calls + "rooms/<uuid:room_id>/", _calls_api.CallDetailView.as_view(), name="crm-calls-page-detail"),
        path(_calls + "rooms/<uuid:room_id>/enter/", _calls_api.RoomEnterView.as_view(), name="crm-calls-page-enter"),
        path(_calls + "rooms/<uuid:room_id>/close/", _calls_api.RoomCloseView.as_view(), name="crm-calls-page-end"),
        path(_calls + "rooms/<uuid:room_id>/release-seat/", _calls_api.RoomReleaseSeatView.as_view(), name="crm-calls-page-release-seat"),
    ]


# A consumer app (consumers/<id>) may ship its own routes as `ext_urls`; the core mounts them under
# one prefix per consumer and imports nothing of theirs by name. They need native Sales, which they read.
if apps.is_installed("cmdop_crm.crm.apps.sales") and apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts"):
    from .apps.inquiry_contacts.workspace_configuration import WorkspaceConfigurationView

    urlpatterns.append(path("tenants/<uuid:tenant_id>/projects/<uuid:project_id>/sales/schema/",
                            WorkspaceConfigurationView.as_view(), name="crm-workspace-configuration"))

if apps.is_installed("cmdop_crm.crm.apps.sales"):
    for _config in apps.get_app_configs():
        _consumer, _module = getattr(_config, "consumer_id", None), getattr(_config, "ext_urls", None)
        if _consumer and _module:
            urlpatterns.append(path(f"tenants/<uuid:tenant_id>/projects/<uuid:project_id>/ext/{_consumer}/",
                                    include(_module)))
