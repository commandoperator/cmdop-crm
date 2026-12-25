"""The registered CRM host verifies the selected inbox against its live grants."""
import re
from uuid import UUID

from django_cfg.modules.django_generator.openapi.spectacular.schema import PathBasedAutoSchema
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework import serializers
from rest_framework.response import Response

from apps.communications.source_api import (
    MailAccessErrorSerializer, MailAuthenticationErrorSerializer, SelectedConversationSerializer,
    _InboxReadView, _InboxResponseSerializer,
)
from django.conf import settings

from django.http import Http404, HttpResponse, StreamingHttpResponse
from django.utils.crypto import constant_time_compare
from django.views import View

from apps.communications import production_files
from apps.communications.registry import MailUnavailable
from apps.communications.registry import selected_thread_scope

from .live import read_live
from .queue import STATES
from .replying import ReplyRefused, may_reply, open_reply
from .workspace import (
    INBOX_PAGE_SIZE, SEARCH_LIMIT, THREAD_PAGE_SIZE, MuteUnsure, NoSenderAddress, SenderChanged, add_thread_sender, set_sender_muted, set_thread_done, snooze_thread, unmute_sender, list_workspace_inbox_inquiries,
    list_workspace_inbox_projects, list_workspace_inbox_threads, read_workspace_inbox_access,
    read_workspace_mail_settings, SETTINGS_MAILBOX_LIMIT, SETTINGS_MUTED_LIMIT,
)


class WorkspaceInboxReceiptSerializer(_InboxResponseSerializer):
    viewerId = serializers.CharField()
    tenantId = serializers.UUIDField()
    projectId = serializers.UUIDField()
    viewId = serializers.ChoiceField(choices=("inbox",))
    accessRevision = serializers.RegexField(r"^[0-9a-f]{64}$", min_length=64, max_length=64)


class _WorkspaceReadView(_InboxReadView):
    def verified_read(self, request, reader, **scope):
        snapshot = self.scoped_reader(request, reader, **scope)
        auth = request.successful_authenticator
        raw = auth.get_raw_token(auth.get_header(request))
        try:
            data = snapshot()
        except PermissionDenied:
            # Account revocation or expiry can win while the project reader is waiting for its tenant lock.
            auth.get_user(auth.get_validated_token(raw))
            auth.get_validated_token(raw)
            raise
        auth.get_validated_token(raw)
        return data


class WorkspaceInboxAccessView(_WorkspaceReadView):
    def get(self, request, tenant_id, project_id):
        receipt = self.verified_read(request, read_workspace_inbox_access, tenant_id=tenant_id, project_id=project_id)
        return Response(WorkspaceInboxReceiptSerializer(receipt).data)

    get.schema = PathBasedAutoSchema()
    get = extend_schema(
        tags=["crm"],
        operation_id="crm_workspace_inbox_access",
        responses={200: WorkspaceInboxReceiptSerializer, 400: list[str], 401: MailAuthenticationErrorSerializer,
                   403: MailAccessErrorSerializer, 406: MailAccessErrorSerializer},
    )(get)


class InboxProjectSerializer(_InboxResponseSerializer):
    projectId = serializers.UUIDField()
    displayName = serializers.CharField(allow_null=True, help_text="At most 160 Unicode code points.")
    mailConnected = serializers.BooleanField(help_text="A readable mail route serves this project for the viewer.")


class InboxProjectsPageSerializer(_InboxResponseSerializer):
    viewerId = serializers.CharField()
    tenantId = serializers.UUIDField()
    projects = InboxProjectSerializer(many=True, max_length=INBOX_PAGE_SIZE)
    nextCursor = serializers.UUIDField(allow_null=True)


class _WorkspacePageView(_WorkspaceReadView):
    allowed_query_parameters = frozenset({"after"})

    def cursor(self, request, resource):
        values = request.query_params.getlist("after")
        if not values:
            return None
        try:
            after = UUID(values[0])
        except ValueError:
            raise ValidationError(f"Invalid {resource} cursor.") from None
        if len(values) != 1 or str(after) != values[0]:
            raise ValidationError(f"Invalid {resource} cursor.")
        return after


class WorkspaceInboxProjectsView(_WorkspacePageView):
    def get(self, request, tenant_id):
        after = self.cursor(request, "project")
        page = self.verified_read(request, list_workspace_inbox_projects, tenant_id=tenant_id, after=after)
        return Response(InboxProjectsPageSerializer(page).data)

    get.schema = PathBasedAutoSchema()
    get = extend_schema(
        tags=["crm"],
        operation_id="crm_workspace_inbox_projects",
        parameters=[OpenApiParameter("after", OpenApiTypes.UUID, OpenApiParameter.QUERY,
                                     description="An exclusive project UUID in canonical lowercase format.")],
        responses={200: InboxProjectsPageSerializer, 400: list[str], 401: MailAuthenticationErrorSerializer,
                   403: MailAccessErrorSerializer, 406: MailAccessErrorSerializer},
    )(get)


class InboxInquiriesPageSerializer(_InboxResponseSerializer):
    viewerId = serializers.CharField()
    tenantId = serializers.UUIDField()
    projectId = serializers.UUIDField()
    inquiries = SelectedConversationSerializer(many=True, max_length=INBOX_PAGE_SIZE)
    nextCursor = serializers.UUIDField(allow_null=True)


class WorkspaceInboxInquiriesView(_WorkspacePageView):
    def get(self, request, tenant_id, project_id):
        page = self.verified_read(request, list_workspace_inbox_inquiries, tenant_id=tenant_id,
                                  project_id=project_id, after=self.cursor(request, "inquiry"))
        return Response(InboxInquiriesPageSerializer(page).data)

    get.schema = PathBasedAutoSchema()
    get = extend_schema(
        tags=["crm"],
        operation_id="crm_workspace_inbox_inquiries",
        parameters=[OpenApiParameter("after", OpenApiTypes.UUID, OpenApiParameter.QUERY,
                                     description="An exclusive source UUID in canonical lowercase format.")],
        responses={200: InboxInquiriesPageSerializer, 400: list[str], 401: MailAuthenticationErrorSerializer,
                   403: MailAccessErrorSerializer, 406: MailAccessErrorSerializer},
    )(get)


class InboxThreadSerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    senderName = serializers.CharField(allow_null=True, max_length=200)
    senderEmail = serializers.EmailField(allow_null=True, max_length=254)
    subject = serializers.CharField(allow_blank=True, max_length=240)
    snippet = serializers.CharField(allow_blank=True, max_length=200)
    latestMessageAt = serializers.DateTimeField()
    messageCount = serializers.IntegerField(min_value=1)
    unread = serializers.BooleanField()
    contactId = serializers.UUIDField(allow_null=True, help_text=(
        "The person in this project's People holding the sender's exact email, or null. A match never merges."))
    queue = serializers.ChoiceField(choices=STATES)
    wakeOn = serializers.DateField(allow_null=True, help_text=(
        "The day a person put this conversation off to. `snoozed` until then; the day stays until somebody acts or a newer message comes."))
    brand = serializers.CharField(allow_null=True, max_length=40, help_text=(
        "The name of the mailbox's address this conversation came to, or null for the account itself."))


class ThreadDoneRequestSerializer(serializers.Serializer):
    done = serializers.BooleanField()
    seen = serializers.DateTimeField(help_text="`latestMessageAt` of this thread as the list showed it.")


class ThreadDoneSerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    done = serializers.BooleanField(help_text="False when a newer message keeps the conversation in its queue.")


class ThreadSnoozeRequestSerializer(serializers.Serializer):
    day = serializers.DateField(help_text="The conversation comes back on this day: after today, within two years.")
    seen = serializers.DateTimeField(help_text="`latestMessageAt` of this thread as the list showed it.")


class ThreadSnoozeSerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    wakeOn = serializers.DateField(allow_null=True, help_text="Null when a newer message keeps the conversation in its queue.")


class InboxThreadsPageSerializer(_InboxResponseSerializer):
    viewerId = serializers.CharField()
    tenantId = serializers.UUIDField()
    projectId = serializers.UUIDField()
    threads = InboxThreadSerializer(many=True, max_length=THREAD_PAGE_SIZE)
    truncated = serializers.BooleanField(help_text="More threads exist than this newest page shows.")


class WorkspaceInboxThreadsView(_WorkspaceReadView):
    allowed_query_parameters = frozenset({"after"})

    def get(self, request, tenant_id, project_id):
        if any(len(request.query_params.getlist(name)) > 1 for name in request.query_params):
            raise ValidationError("Unexpected query.")
        after = request.query_params.get("after")
        try:
            known = None if after is None else UUID(after)
            if after is not None and str(known) != after:
                raise ValueError("Invalid page.")
            page = self.verified_read(request, list_workspace_inbox_threads, tenant_id=tenant_id, project_id=project_id,
                                      after=known)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return Response(InboxThreadsPageSerializer(page).data)

    get.schema = PathBasedAutoSchema()
    get = extend_schema(
        tags=["crm"],
        operation_id="crm_workspace_inbox_threads",
        parameters=[OpenApiParameter("after", OpenApiTypes.UUID, OpenApiParameter.QUERY, required=False,
                                     description="The last conversation of the page before.")],
        responses={200: InboxThreadsPageSerializer, 400: list[str], 401: MailAuthenticationErrorSerializer,
                   403: MailAccessErrorSerializer, 406: MailAccessErrorSerializer},
    )(get)


class ThreadSearchSerializer(serializers.Serializer):
    search = serializers.CharField(max_length=SEARCH_LIMIT, help_text="Words that all stand in the sender, the subject or the beginning of the text.")
    after = serializers.UUIDField(allow_null=True, help_text="The last conversation of the page before.")


class WorkspaceInboxThreadsSearchView(_WorkspaceReadView):
    """POST, and it only reads: the words name clients, so they stand in the body and in no access log."""
    http_method_names = ["post"]

    def post(self, request, tenant_id, project_id):
        incoming = ThreadSearchSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        if set(request.data) != {"search", "after"}:
            raise ValidationError("Unexpected fields.")
        try:
            page = self.verified_read(request, list_workspace_inbox_threads, tenant_id=tenant_id, project_id=project_id, **incoming.validated_data)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return Response(InboxThreadsPageSerializer(page).data)

    post.schema = PathBasedAutoSchema()
    post = extend_schema(tags=["crm"], operation_id="crm_workspace_inbox_threads_search", request=ThreadSearchSerializer,
                         responses={200: InboxThreadsPageSerializer, 400: list[str], 401: MailAuthenticationErrorSerializer,
                                    403: MailAccessErrorSerializer, 406: MailAccessErrorSerializer})(post)


class LiveThreadFileSerializer(_InboxResponseSerializer):
    ref = serializers.CharField(max_length=1024, help_text="Signed; send it back unchanged to open the file.")
    name = serializers.CharField(max_length=120, help_text="The sender's file name, or a kind such as \"PDF file\".")
    named = serializers.BooleanField(help_text="False when the provider gave no name and `name` is the kind.")
    size = serializers.IntegerField(min_value=0)
    kind = serializers.CharField(max_length=32)
    tooLarge = serializers.BooleanField(help_text="Over the 25 MB the CRM will stream.")


class LiveThreadMessageSerializer(_InboxResponseSerializer):
    authorName = serializers.CharField(allow_null=True, max_length=200)
    author = serializers.EmailField(allow_null=True, max_length=254)
    receivedAt = serializers.DateTimeField()
    body = serializers.CharField(allow_blank=True, max_length=16000, trim_whitespace=False,
                                 help_text="Plain text only; markup is never returned.")
    bodyTruncated = serializers.BooleanField()
    attachments = serializers.IntegerField(min_value=0, max_value=100)
    files = LiveThreadFileSerializer(many=True, max_length=100,
                                     help_text="Files to open on demand; inline parts are left out.")


class LiveThreadSerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    state = serializers.ChoiceField(choices=("ready", "busy", "unavailable"),
                                    help_text="busy: the provider asked us to wait; try again later.")
    messages = LiveThreadMessageSerializer(many=True, max_length=20)
    truncated = serializers.BooleanField(help_text="The thread has more than the 20 messages shown.")
    mayReply = serializers.BooleanField(help_text="This person may answer from here: sending is on for this mailbox and for them.")


class WorkspaceInboxThreadView(_WorkspaceReadView):
    """Read one production thread live from the provider. Nothing is stored and nothing is sent."""

    def get(self, request, tenant_id, project_id, source_id):
        selection = dict(tenant_id=tenant_id, project_id=project_id, source_id=source_id)
        seen = []

        def scope_now():
            seen.append(self.verified_read(request, selected_thread_scope, **selection))
            return seen[-1]
        result = read_live(scope_now, source_id=source_id)
        return Response(LiveThreadSerializer({"sourceId": source_id, "state": result.state,
                                              "mayReply": result.state == "ready" and may_reply(user_id=request.user.pk, scope=seen[-1]),
                                              "messages": list(result.messages),
                                              "truncated": result.truncated}).data)

    get.schema = PathBasedAutoSchema()
    get = extend_schema(
        tags=["crm"],
        operation_id="crm_workspace_inbox_thread",
        responses={200: LiveThreadSerializer, 400: list[str], 401: MailAuthenticationErrorSerializer,
                   403: MailAccessErrorSerializer, 406: MailAccessErrorSerializer},
    )(get)


class FileLinkRequestSerializer(serializers.Serializer):
    ref = serializers.CharField(max_length=1024)


class FileLinkSerializer(_InboxResponseSerializer):
    url = serializers.URLField(help_text="On the files origin; works once, for 60 seconds.")
    expiresIn = serializers.IntegerField(min_value=1)


class WorkspaceThreadFileLinkView(_WorkspaceReadView):
    """POST: a one-use link to one file of this thread on the separate files origin.

    The reader's mail grant for the thread is checked now and again when the link is used. Off (503) until the
    deployment names its files origin.
    """
    http_method_names = ["post"]

    def post(self, request, tenant_id, project_id, source_id):
        incoming = FileLinkRequestSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        if set(request.data) != {"ref"}:
            raise ValidationError("Unexpected field.")
        origin = getattr(settings, "CRM_FILES_ORIGIN", None)
        scope = self.verified_read(request, selected_thread_scope, tenant_id=tenant_id, project_id=project_id,
                                   source_id=source_id)
        if not origin or scope.provider != "nylas" or scope.observation != "complete":
            return Response({"detail": "Files are not available."}, status=503)
        try:
            url = production_files.issue_link(origin=origin, tenant_id=tenant_id, project_id=project_id,
                                              source_id=source_id, user_id=request.user.pk,
                                              ref=incoming.validated_data["ref"])
        except MailUnavailable:
            raise ValidationError("Unknown file.") from None
        return Response(FileLinkSerializer({"url": url, "expiresIn": production_files.LINK_SECONDS}).data)

    post.schema = PathBasedAutoSchema()
    post = extend_schema(
        tags=["crm"],
        operation_id="crm_workspace_inbox_thread_file_link",
        request=FileLinkRequestSerializer,
        responses={200: FileLinkSerializer, 400: list[str], 401: MailAuthenticationErrorSerializer,
                   403: MailAccessErrorSerializer, 406: MailAccessErrorSerializer, 503: MailAccessErrorSerializer},
    )(post)


class MailFileView(View):
    """GET for the files origin only: its service secret, then a one-use link; the reader's grant is checked again.

    Not a browser route and not in the schema: without the secret setting, or with a wrong secret, it does not exist.
    """
    http_method_names = ["get"]

    def get(self, request, token):
        secret = getattr(settings, "CRM_FILES_SERVICE_SECRET", None)
        offered = request.headers.get("X-CRM-Files-Secret", "")
        if secret is None or request.GET or not constant_time_compare(offered, secret.get_secret_value()):
            raise Http404()
        try:
            link = production_files.redeem_link(token)
            scope = selected_thread_scope(user_id=link.user_id, tenant_id=link.tenant_id,
                                          project_id=link.project_id, source_id=link.source_id)
        except Exception:  # noqa: BLE001 — every refusal looks the same to the caller
            raise Http404() from None
        key = getattr(settings, "CRM_NYLAS_API_KEY", None)
        if key is None or scope.provider != "nylas":
            raise Http404()
        try:
            opened = production_files.open_file(physical_ref=scope.physical_ref, file=link.file, key=key,
                                                transport_factory=production_files.sync_tls_transport)
        except production_files.FileBusy:
            return _plain(503, "busy")
        except production_files.FileTooLarge:
            return _plain(413, "too large")
        except (production_files.FileGone, MailUnavailable, ValueError):
            return _plain(410, "gone")
        response = StreamingHttpResponse(opened.chunks)
        for name, value in production_files.response_headers(opened, link.file.name).items():
            response[name] = value
        return response


def _plain(status, text):
    response = HttpResponse(text, status=status, content_type="text/plain; charset=utf-8")
    response["Cache-Control"] = "private, no-store"
    return response


class ThreadSenderRequestSerializer(serializers.Serializer):
    commandId = serializers.UUIDField(help_text="One click; a repeat with the same key returns the same person.")


class ThreadSenderSerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    contactId = serializers.UUIDField()
    created = serializers.BooleanField(help_text="False when the sender was already in People of this project.")


class WorkspaceThreadSenderView(_WorkspaceReadView):
    """POST: add the sender of one thread to People of this project (directory create and channel grants)."""
    http_method_names = ["post"]

    def post(self, request, tenant_id, project_id, source_id):
        incoming = ThreadSenderRequestSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        if set(request.data) != {"commandId"}:
            raise ValidationError("Unexpected fields.")
        expected = request.headers.get("If-Match", "")
        if not re.fullmatch(r'"[0-9a-f]{64}"', expected):
            return Response({"detail": "Refresh the saved sender before adding."}, status=412)
        try:
            result = self.verified_read(request, add_thread_sender, tenant_id=tenant_id, project_id=project_id,
                                        source_id=source_id, command_id=incoming.validated_data["commandId"],
                                        expected_sender=expected)
        except SenderChanged:
            return Response({"detail": "Refresh the saved sender before adding."}, status=412)
        except NoSenderAddress:
            return Response({"detail": "This conversation has no sender address."}, status=409)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return Response(ThreadSenderSerializer(result).data)

    post.schema = PathBasedAutoSchema()
    post = extend_schema(
        tags=["crm"],
        operation_id="crm_workspace_inbox_thread_sender",
        parameters=[OpenApiParameter(
            "If-Match", OpenApiTypes.STR, OpenApiParameter.HEADER, required=True,
            description='Quoted lowercase SHA-256 of compact UTF-8 JSON ["crm-sender-v1",sourceId,'
                        'senderName or "",senderEmail or ""] from the saved thread.',
        )],
        request=ThreadSenderRequestSerializer,
        responses={200: ThreadSenderSerializer, 400: list[str], 401: MailAuthenticationErrorSerializer,
                   403: MailAccessErrorSerializer, 406: MailAccessErrorSerializer, 409: MailAccessErrorSerializer,
                   412: MailAccessErrorSerializer},
    )(post)


class ThreadReplySerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    replySourceId = serializers.UUIDField(help_text="Drafts, review, confirmation and receipt of this reply name it.")


class ThreadReplyRefusedSerializer(_InboxResponseSerializer):
    reason = serializers.ChoiceField(choices=ReplyRefused.REASONS)


class WorkspaceThreadReplyView(_WorkspaceReadView):
    """POST: open one conversation for a reply. Mounted only with the review host; nothing is sent."""
    http_method_names = ["post"]
    host = None

    def post(self, request, tenant_id, project_id, source_id):
        if request.data != {}:
            raise ValidationError("Unexpected fields.")
        selection = dict(tenant_id=tenant_id, project_id=project_id, source_id=source_id)
        scope = self.verified_read(request, selected_thread_scope, **selection)
        try:
            opened = open_reply(user_id=request.user.pk, scope=scope, host=self.host)
        except ReplyRefused as refused:
            return Response(ThreadReplyRefusedSerializer({"reason": refused.reason}).data, status=422)
        # The read took seconds: the answer still needs a current session and grant.
        self.verified_read(request, selected_thread_scope, **selection)
        return Response(ThreadReplySerializer({"sourceId": source_id, "replySourceId": opened}).data)

    post.schema = PathBasedAutoSchema()
    post = extend_schema(
        tags=["crm"], operation_id="crm_workspace_inbox_thread_reply", request=None,
        responses={200: ThreadReplySerializer, 400: list[str], 401: MailAuthenticationErrorSerializer,
                   403: MailAccessErrorSerializer, 406: MailAccessErrorSerializer, 422: ThreadReplyRefusedSerializer},
    )(post)


class WorkspaceThreadDoneView(_WorkspaceReadView):
    """POST: this conversation is done up to the newest message seen, or comes back. Only the CRM's own queues change."""
    http_method_names = ["post"]

    def post(self, request, tenant_id, project_id, source_id):
        incoming = ThreadDoneRequestSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        if set(request.data) != {"done", "seen"} or type(request.data["done"]) is not bool:
            raise ValidationError("Unexpected fields.")
        try:
            result = self.verified_read(request, set_thread_done, tenant_id=tenant_id, project_id=project_id,
                                        source_id=source_id, **incoming.validated_data)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return Response(ThreadDoneSerializer(result).data)

    post.schema = PathBasedAutoSchema()
    post = extend_schema(
        tags=["crm"],
        operation_id="crm_workspace_inbox_thread_done",
        request=ThreadDoneRequestSerializer,
        responses={200: ThreadDoneSerializer, 400: list[str], 401: MailAuthenticationErrorSerializer,
                   403: MailAccessErrorSerializer, 406: MailAccessErrorSerializer},
    )(post)


class WorkspaceThreadSnoozeView(_WorkspaceReadView):
    """POST: this conversation leaves its queue until a day, or a newer message. Only the CRM's own queues change."""
    http_method_names = ["post"]

    def post(self, request, tenant_id, project_id, source_id):
        incoming = ThreadSnoozeRequestSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        if set(request.data) != {"day", "seen"}:
            raise ValidationError("Unexpected fields.")
        try:
            result = self.verified_read(request, snooze_thread, tenant_id=tenant_id, project_id=project_id,
                                        source_id=source_id, **incoming.validated_data)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return Response(ThreadSnoozeSerializer(result).data)

    post.schema = PathBasedAutoSchema()
    post = extend_schema(
        tags=["crm"],
        operation_id="crm_workspace_inbox_thread_snooze",
        request=ThreadSnoozeRequestSerializer,
        responses={200: ThreadSnoozeSerializer, 400: list[str], 401: MailAuthenticationErrorSerializer,
                   403: MailAccessErrorSerializer, 406: MailAccessErrorSerializer},
    )(post)


class SenderMuteRequestSerializer(serializers.Serializer):
    muted = serializers.BooleanField()
    sure = serializers.BooleanField(help_text="The person was told who falls silent and wants it.")


class SenderUnmuteRequestSerializer(serializers.Serializer):
    muted = serializers.BooleanField()


class MuteUnsureSerializer(_InboxResponseSerializer):
    detail = serializers.CharField()
    reason = serializers.ChoiceField(choices=("person", "lead", "shared"))


class SenderMutedSerializer(_InboxResponseSerializer):
    sourceId = serializers.UUIDField()
    muted = serializers.BooleanField()


class SenderUnmutedSerializer(_InboxResponseSerializer):
    id = serializers.UUIDField()
    muted = serializers.BooleanField()


_MUTE_ANSWERS = {400: list[str], 401: MailAuthenticationErrorSerializer, 403: MailAccessErrorSerializer, 406: MailAccessErrorSerializer}


def _flags(request, *names):
    if set(request.data) != set(names) or any(type(request.data[name]) is not bool for name in names):
        raise ValidationError("Unexpected fields.")
    return {name: request.data[name] for name in names}


class WorkspaceSenderMuteView(_WorkspaceReadView):
    """POST: mail from this conversation's sender needs no answer in this project, or does again. Only the CRM's own queues change."""
    http_method_names = ["post"]

    def post(self, request, tenant_id, project_id, source_id):
        SenderMuteRequestSerializer(data=request.data).is_valid(raise_exception=True)
        try:
            result = self.verified_read(request, set_sender_muted, tenant_id=tenant_id, project_id=project_id, source_id=source_id,
                                        **_flags(request, "muted", "sure"))
        except MuteUnsure as doubt:
            return Response({"detail": "Ask before muting.", "reason": str(doubt)}, status=422)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return Response(SenderMutedSerializer(result).data)

    post.schema = PathBasedAutoSchema()
    post = extend_schema(tags=["crm"], operation_id="crm_workspace_inbox_sender_mute", request=SenderMuteRequestSerializer,
                         responses={200: SenderMutedSerializer, 422: MuteUnsureSerializer, **_MUTE_ANSWERS})(post)


class WorkspaceMutedSenderView(_WorkspaceReadView):
    """POST `muted: false`: take one address off the muted list of Settings."""
    http_method_names = ["post"]

    def post(self, request, tenant_id, project_id, muted_id):
        SenderUnmuteRequestSerializer(data=request.data).is_valid(raise_exception=True)
        if _flags(request, "muted")["muted"]:
            raise ValidationError("An address is muted from its conversation.")
        return Response(SenderUnmutedSerializer(self.verified_read(
            request, unmute_sender, tenant_id=tenant_id, project_id=project_id, muted_id=muted_id)).data)

    post.schema = PathBasedAutoSchema()
    post = extend_schema(tags=["crm"], operation_id="crm_workspace_inbox_sender_unmute", request=SenderUnmuteRequestSerializer,
                         responses={200: SenderUnmutedSerializer, **_MUTE_ANSWERS})(post)


class SettingsMutedSerializer(_InboxResponseSerializer):
    id = serializers.UUIDField()
    address = serializers.EmailField(max_length=254)
    since = serializers.DateTimeField()


class SettingsMailboxSerializer(_InboxResponseSerializer):
    provider = serializers.CharField(max_length=32)
    address = serializers.EmailField(allow_null=True, max_length=254)
    read = serializers.BooleanField()
    send = serializers.BooleanField(help_text="The viewer may send reviewed replies from this mailbox now.")
    sending = serializers.ChoiceField(choices=("open", "stopped"))


class SettingsViewerSerializer(_InboxResponseSerializer):
    name = serializers.CharField(allow_null=True, max_length=200)
    email = serializers.EmailField(allow_null=True, max_length=254)


class WorkspaceMailSettingsSerializer(_InboxResponseSerializer):
    viewerId = serializers.CharField()
    tenantId = serializers.UUIDField()
    projectId = serializers.UUIDField()
    truncated = serializers.BooleanField()
    mailboxes = SettingsMailboxSerializer(many=True, max_length=SETTINGS_MAILBOX_LIMIT)
    muted = SettingsMutedSerializer(many=True, max_length=SETTINGS_MUTED_LIMIT)
    mutedTruncated = serializers.BooleanField()
    viewer = SettingsViewerSerializer()
    review = serializers.ChoiceField(choices=("always",))
    automatic = serializers.ChoiceField(choices=("off",))


class WorkspaceMailSettingsView(_WorkspaceReadView):
    """The V2 Settings read: the viewer's own mailboxes in this project, no credential and no other member."""

    def get(self, request, tenant_id, project_id):
        data = self.verified_read(request, read_workspace_mail_settings, tenant_id=tenant_id, project_id=project_id)
        return Response(WorkspaceMailSettingsSerializer(data).data)

    get.schema = PathBasedAutoSchema()
    get = extend_schema(
        tags=["crm"],
        operation_id="crm_workspace_mail_settings",
        responses={200: WorkspaceMailSettingsSerializer, 400: list[str], 401: MailAuthenticationErrorSerializer,
                   403: MailAccessErrorSerializer, 406: MailAccessErrorSerializer},
    )(get)
