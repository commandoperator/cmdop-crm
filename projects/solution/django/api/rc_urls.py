"""Private framework routes and the workspace reads."""
from django.contrib import admin
from django.urls import path
from django_cfg import add_django_cfg_urls, admin_urlpatterns

from api.rc_workspace import RcWorkspaceView
from apps.crm.apps.contacts.api import (
    DirectoryAccessView, DirectoryAffiliationView, DirectoryAffiliationsView, DirectoryContactMarkView, DirectoryChannelRetireView, DirectoryChannelsView, DirectoryCollectionView, DirectoryDetailView,
    DirectoryPresenceView, DirectorySearchView, NotePresenceView, NotesView,
)
from apps.crm.merge_api import PersonDuplicatesView, PersonMergeUndoView, PersonMergeView
from apps.crm.obligations_api import ObligationsView
from apps.crm.apps.inquiry_contacts.workspace_api import (
    MailFileView, WorkspaceThreadFileLinkView, WorkspaceInboxAccessView, WorkspaceInboxInquiriesView, WorkspaceInboxProjectsView, WorkspaceInboxThreadsView,
    WorkspaceInboxThreadsSearchView, WorkspaceInboxThreadView, WorkspaceMailSettingsView, WorkspaceMutedSenderView, WorkspaceSenderMuteView,
    WorkspaceThreadDoneView, WorkspaceThreadSenderView, WorkspaceThreadSnoozeView,
)

prefix = "apix/crm/tenants/<uuid:tenant_id>/"
inbox = prefix + "projects/<uuid:project_id>/workspace/inbox/"
directory = prefix + "projects/<uuid:project_id>/directory"
# Every write of the directory here has its own route at the gateway and its own grant in Django.
read_only = {"http_method_names": ["get"]}
urlpatterns = [
    path("cfg/accounts/workspace/", RcWorkspaceView.as_view()),
    path("cfg/accounts/workspace/projects/<uuid:project_id>/", RcWorkspaceView.as_view()),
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
] + add_django_cfg_urls(admin_urlpatterns(admin.site))
