"""Authenticated HTTP for the project assistant.

The sales view contract: a JWT session re-verified after the scoped work, `private, no-store`, 403 for anything
outside the caller's grant or threads (never which), 409 for a busy thread, a decided approval, a reused command key,
or no runner on this server. The panel polls "events after seq"; a stream can wrap the same read later.
"""
import re

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, Throttled, ValidationError
from rest_framework.response import Response

from cmdop_crm.crm.apps.sales.api import _Conflict, _SalesView, _schema

from .models import ENGINES, FOCUS_KINDS, PROPOSAL_KINDS, RUN_STATES, Approval
from .services import (
    Busy, LimitReached, NotPending, RunnerUnavailable, ask, assistant_access, decide, list_threads, read_events, read_proposal,
    read_thread, stop,
)

UNAVAILABLE = "Assistant unavailable."
SEQ = re.compile(r"0|[1-9][0-9]{0,9}")
CONFLICTS = {Busy: "A run is already going in this thread.",
             NotPending: "This approval is not waiting for a decision.",
             RunnerUnavailable: "The assistant is not available on this server."}


class AssistantAccessSerializer(serializers.Serializer):
    use = serializers.BooleanField()
    runner = serializers.ChoiceField(choices=("ready", "unavailable"))
    engine = serializers.ChoiceField(choices=ENGINES, allow_null=True)


class AssistantEventSerializer(serializers.Serializer):
    seq = serializers.IntegerField(min_value=1)
    kind = serializers.CharField()
    data = serializers.DictField()


class AssistantApprovalSerializer(serializers.Serializer):
    key = serializers.CharField()
    title = serializers.CharField()
    decision = serializers.ChoiceField(choices=Approval.Decision.values, allow_null=True)


class AssistantRunSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    threadId = serializers.UUIDField(source="thread_id")
    question = serializers.CharField(allow_blank=True)
    state = serializers.ChoiceField(choices=RUN_STATES)
    lastSeq = serializers.IntegerField(source="last_seq", min_value=0)
    createdAt = serializers.DateTimeField(source="created_at")
    events = AssistantEventSerializer(many=True)
    approvals = AssistantApprovalSerializer(many=True)


class AssistantThreadCardSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    title = serializers.CharField()
    engine = serializers.ChoiceField(choices=ENGINES)
    updatedAt = serializers.DateTimeField(source="updated_at")
    active = serializers.BooleanField()


class AssistantThreadListSerializer(serializers.Serializer):
    threads = AssistantThreadCardSerializer(many=True)


class AssistantThreadSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    title = serializers.CharField()
    engine = serializers.ChoiceField(choices=ENGINES)
    runs = AssistantRunSerializer(many=True)


class AssistantEventPageSerializer(serializers.Serializer):
    runId = serializers.UUIDField(source="run_id")
    state = serializers.ChoiceField(choices=RUN_STATES)
    lastSeq = serializers.IntegerField(source="last_seq", min_value=0)
    events = AssistantEventSerializer(many=True)


class _Body(serializers.Serializer):
    """Refuses unknown fields."""
    commandId = serializers.UUIDField()

    def to_internal_value(self, data):
        if not hasattr(data, "keys") or set(data.keys()) - set(self.fields):
            raise serializers.ValidationError({"non_field_errors": ["Unexpected field."]})
        return super().to_internal_value(data)


class AssistantFocusSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=FOCUS_KINDS)
    id = serializers.UUIDField()


class AssistantAskSerializer(_Body):
    threadId = serializers.UUIDField(required=False, allow_null=True, default=None)
    # The record the person has open ("Agent sees"); the agent reads it under the person's grants.
    focus = AssistantFocusSerializer(required=False, allow_null=True, default=None)
    # The service caps the question at 16 KiB of UTF-8; this bound only stops oversized bodies early.
    question = serializers.CharField(max_length=16 * 1024, trim_whitespace=False)


class AssistantProposalSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    runId = serializers.UUIDField(source="run_id")
    kind = serializers.ChoiceField(choices=PROPOSAL_KINDS)
    title = serializers.CharField()
    targetKind = serializers.ChoiceField(source="target_kind", choices=FOCUS_KINDS)
    targetId = serializers.UUIDField(source="target_id")
    payload = serializers.DictField()
    createdAt = serializers.DateTimeField(source="created_at")


class AssistantStopSerializer(_Body):
    pass


class AssistantDecideSerializer(_Body):
    approval = serializers.CharField(max_length=64)
    decision = serializers.ChoiceField(choices=Approval.Decision.values)


class _AssistantView(_SalesView):
    def run(self, request, work, **scope):
        try:
            return super().run(request, work, **scope)
        except PermissionDenied:
            raise PermissionDenied(UNAVAILABLE) from None
        except LimitReached as reached:
            raise Throttled(wait=reached.seconds, detail="Assistant limit reached.") from None  # 429 with Retry-After
        except tuple(CONFLICTS) as exc:
            raise _Conflict(CONFLICTS[type(exc)]) from None


class AssistantAccessView(_AssistantView):
    @_schema("crm_assistant_access", AssistantAccessSerializer)
    def get(self, request, tenant_id, project_id):
        self.reject_query(request)
        return Response(AssistantAccessSerializer(self.run(
            request, assistant_access, tenant_id=tenant_id, project_id=project_id)).data)


class AssistantThreadsView(_AssistantView):
    @_schema("crm_assistant_threads", AssistantThreadListSerializer)
    def get(self, request, tenant_id, project_id):
        self.reject_query(request)
        rows = self.run(request, list_threads, tenant_id=tenant_id, project_id=project_id)
        return Response(AssistantThreadListSerializer({"threads": rows}).data)

    @_schema("crm_assistant_ask", AssistantRunSerializer, request=AssistantAskSerializer, conflict=True)
    def post(self, request, tenant_id, project_id):
        def work(actor_id, commandId, threadId, question, focus, **scope):
            return ask(actor_id=actor_id, **scope, thread_id=threadId, question=question, command_id=commandId,
                       focus=(focus["kind"], focus["id"]) if focus else None)
        return self.command(request, AssistantAskSerializer, work, AssistantRunSerializer,
                            tenant_id=tenant_id, project_id=project_id)


class AssistantThreadView(_AssistantView):
    @_schema("crm_assistant_thread", AssistantThreadSerializer, path=("thread_id",))
    def get(self, request, tenant_id, project_id, thread_id):
        self.reject_query(request)
        return Response(AssistantThreadSerializer(self.run(
            request, read_thread, tenant_id=tenant_id, project_id=project_id, thread_id=thread_id)).data)


class AssistantEventsView(_AssistantView):
    @_schema("crm_assistant_events", AssistantEventPageSerializer, path=("run_id",), query=[
        OpenApiParameter("after", OpenApiTypes.INT, OpenApiParameter.QUERY, required=False)])
    def get(self, request, tenant_id, project_id, run_id):
        self.reject_query(request, {"after"})
        raw = request.query_params.get("after", "0")
        if not SEQ.fullmatch(raw):
            raise ValidationError("Invalid sequence number.")
        page = self.run(request, read_events, tenant_id=tenant_id, project_id=project_id, run_id=run_id,
                        after=int(raw))
        return Response(AssistantEventPageSerializer(page).data)


class AssistantStopView(_AssistantView):
    @_schema("crm_assistant_stop", AssistantRunSerializer, path=("run_id",), request=AssistantStopSerializer, conflict=True)
    def post(self, request, tenant_id, project_id, run_id):
        def work(actor_id, commandId, **scope):
            return stop(actor_id=actor_id, **scope, command_id=commandId)
        return self.command(request, AssistantStopSerializer, work, AssistantRunSerializer,
                            tenant_id=tenant_id, project_id=project_id, run_id=run_id)


class AssistantDecideView(_AssistantView):
    @_schema("crm_assistant_decide", AssistantRunSerializer, path=("run_id",), request=AssistantDecideSerializer,
             conflict=True)
    def post(self, request, tenant_id, project_id, run_id):
        def work(actor_id, commandId, approval, decision, **scope):
            return decide(actor_id=actor_id, **scope, approval_key=approval, decision=decision, command_id=commandId)
        return self.command(request, AssistantDecideSerializer, work, AssistantRunSerializer,
                            tenant_id=tenant_id, project_id=project_id, run_id=run_id)



class AssistantProposalView(_AssistantView):
    @_schema("crm_assistant_proposal", AssistantProposalSerializer, path=("proposal_id",))
    def get(self, request, tenant_id, project_id, proposal_id):
        self.reject_query(request)
        return Response(AssistantProposalSerializer(self.run(
            request, read_proposal, tenant_id=tenant_id, project_id=project_id, proposal_id=proposal_id)).data)
