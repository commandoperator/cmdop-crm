"""Authenticated HTTP contracts for native Leads and Deals.

Same contract as the directory: a JWT session re-verified after the scoped work, `private, no-store`,
403 for anything outside the caller's grant (never which), 409 for a stale version, a reused command key,
or an unconfirmed final stage. Lead intake is a trusted producer path and has no operator route.
"""
from typing import ClassVar
from uuid import UUID

from django.contrib.auth import get_user_model
from django.db import router, transaction
from django.utils.cache import patch_vary_headers
from django.utils.decorators import method_decorator
from django_cfg.middleware.authentication import JWTAuthenticationWithLastLogin
from django_cfg.modules.django_generator.openapi.spectacular.schema import PathBasedAutoSchema
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from cmdop_crm.access.services import ALIAS, AccessUnavailable
from cmdop_crm.crm.apps.contacts.services import CommandConflict, VersionConflict

from .models import StageChange
from .reads import DEAL_TABLE_LIMIT, get_board, get_deal_detail, get_lead, get_sales_access, list_deals, list_leads
from .services import (
    LEAD_STATUSES, DealInUse, FinalStageUnconfirmed, attach_lead, convert_lead, move_stage, set_lead_status, undo_convert,
    set_next_follow_up, undo_stage_change,
)

UNAVAILABLE = "Sales unavailable."
CONFLICTS = {CommandConflict: "Command already used with different input.",
             VersionConflict: "Record changed; reload before editing.",
             DealInUse: "Somebody worked on this deal; close it instead.",
             FinalStageUnconfirmed: "A final stage needs an explicit confirmation."}


# Serializers ------------------------------------------------------------------------------------------

class SalesErrorSerializer(serializers.Serializer):
    detail = serializers.CharField()


class SalesAccessSerializer(serializers.Serializer):
    read = serializers.BooleanField()
    change = serializers.BooleanField()
    final = serializers.BooleanField()
    viewerId = serializers.CharField(source="viewer_id")
    tenantId = serializers.UUIDField(source="tenant_id")
    projectId = serializers.UUIDField(source="project_id")
    accessRevision = serializers.RegexField(r"^[0-9a-f]{64}$", source="access_revision")


class LeadCardSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField(allow_blank=True)
    status = serializers.ChoiceField(choices=LEAD_STATUSES)
    receivedAt = serializers.DateTimeField(source="received_at")
    source = serializers.CharField(allow_blank=True)
    form = serializers.CharField(allow_blank=True)
    intakeEmail = serializers.CharField(source="intake_email", allow_blank=True)
    contactId = serializers.UUIDField(source="contact_id", allow_null=True)
    dealId = serializers.UUIDField(source="deal_id", allow_null=True)
    version = serializers.IntegerField(min_value=1)


class LeadPageSerializer(serializers.Serializer):
    leads = LeadCardSerializer(many=True, max_length=100)
    nextCursor = serializers.UUIDField(allow_null=True)


class OpenDealSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField(allow_blank=True)
    stage = serializers.CharField()


class LeadMatchSerializer(serializers.Serializer):
    contactId = serializers.UUIDField(source="contact_id")
    name = serializers.CharField()
    by = serializers.ChoiceField(choices=("email", "phone"))
    present = serializers.BooleanField()
    # Their newest open deal, which this inquiry may join.
    openDeal = OpenDealSerializer(source="open_deal", allow_null=True)


class PipelineStartSerializer(serializers.Serializer):
    key = serializers.CharField()
    name = serializers.CharField()
    firstStage = serializers.CharField(source="first_stage")


class LeadDetailSerializer(serializers.Serializer):
    lead = LeadCardSerializer(source="card")
    intakePhone = serializers.CharField(source="intake_phone", allow_blank=True)
    intakeCompany = serializers.CharField(source="intake_company", allow_blank=True)
    message = serializers.CharField(allow_blank=True)
    adConsent = serializers.BooleanField(source="ad_consent", allow_null=True)
    nextStepOn = serializers.DateField(source="next_step_on", allow_null=True)
    # "", email, phone, telegram or whatsapp: a plain text, because the generated client knows no blank choice.
    contactChannel = serializers.CharField(source="contact_channel", allow_blank=True)
    contactHandle = serializers.CharField(source="contact_handle", allow_blank=True)
    details = serializers.DictField(child=serializers.CharField())
    # An answer prepared elsewhere; a person sends it from their own program.
    replySubject = serializers.CharField(source="reply_subject", allow_blank=True)
    replyText = serializers.CharField(source="reply_text", allow_blank=True)
    replyAuthor = serializers.CharField(source="reply_author", allow_blank=True)
    replyPreparedAt = serializers.DateTimeField(source="reply_prepared_at", allow_null=True)
    # The person asked not to be contacted: the page offers no reply.
    doNotContact = serializers.BooleanField(source="do_not_contact")
    # Who has this address already, and where a new deal starts; null and [] once the inquiry has its deal.
    match = LeadMatchSerializer(allow_null=True)
    pipelines = PipelineStartSerializer(many=True)


class LeadStateSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=LEAD_STATUSES)
    version = serializers.IntegerField(min_value=1)
    dealId = serializers.UUIDField(source="deal_id", allow_null=True)


class DealCardSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    stage = serializers.CharField()
    budgetBand = serializers.CharField(source="budget_band", allow_blank=True)
    closeProbability = serializers.IntegerField(source="close_probability", allow_null=True, min_value=0, max_value=100)
    nextFollowUpOn = serializers.DateField(source="next_follow_up_on", allow_null=True)
    version = serializers.IntegerField(min_value=1)


class DealTableRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    stage = serializers.CharField()
    budgetBand = serializers.CharField(source="budget_band", allow_blank=True)
    closeProbability = serializers.IntegerField(source="close_probability", allow_null=True, min_value=0, max_value=100)
    probabilityReason = serializers.CharField(source="probability_reason", allow_blank=True)
    nextFollowUpOn = serializers.DateField(source="next_follow_up_on", allow_null=True)
    closingOn = serializers.DateField(source="closing_on", allow_null=True)
    onHoldUntil = serializers.DateField(source="on_hold_until", allow_null=True)
    area = serializers.CharField(allow_blank=True)
    product = serializers.ListField(child=serializers.CharField())
    nextStep = serializers.CharField(source="next_step", allow_blank=True)
    version = serializers.IntegerField(min_value=1)


class DealTableSerializer(serializers.Serializer):
    pipeline = serializers.CharField(allow_blank=True)
    total = serializers.IntegerField(min_value=0)
    deals = DealTableRowSerializer(many=True)
    nextCursor = serializers.UUIDField(source="next_cursor", allow_null=True)


class PipelineOptionSerializer(serializers.Serializer):
    key = serializers.CharField()
    name = serializers.CharField()


class BoardStageSerializer(serializers.Serializer):
    key = serializers.CharField()
    name = serializers.CharField()
    outcome = serializers.ChoiceField(choices=("open", "won", "lost"))
    weight = serializers.IntegerField(min_value=0, max_value=100)
    count = serializers.IntegerField(min_value=0)
    withBudget = serializers.IntegerField(source="with_budget", min_value=0)
    deals = DealCardSerializer(many=True)
    truncated = serializers.BooleanField()


class BoardSerializer(serializers.Serializer):
    pipeline = serializers.CharField(allow_blank=True)
    pipelines = PipelineOptionSerializer(many=True)
    stages = BoardStageSerializer(many=True)

    def to_representation(self, board):
        return {"pipeline": board.pipeline, "pipelines": [{"key": k, "name": n} for k, n in board.pipelines],
                "stages": BoardStageSerializer(board.stages, many=True).data}


class ParticipantSerializer(serializers.Serializer):
    contactId = serializers.UUIDField(source="contact_id")
    name = serializers.CharField()
    role = serializers.CharField()


class StageEventSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    fromStage = serializers.CharField(source="from_stage", allow_null=True)
    toStage = serializers.CharField(source="to_stage")
    evidence = serializers.CharField()
    at = serializers.DateTimeField()
    reverses = serializers.IntegerField(allow_null=True)


class DealDetailSerializer(serializers.Serializer):
    deal = DealCardSerializer(source="card")
    pipeline = serializers.CharField()
    outcome = serializers.ChoiceField(choices=("open", "won", "lost"))
    nextStep = serializers.CharField(source="next_step", allow_blank=True)
    stageEvidence = serializers.CharField(source="stage_evidence", allow_blank=True)
    closingOn = serializers.DateField(source="closing_on", allow_null=True)
    onHoldUntil = serializers.DateField(source="on_hold_until", allow_null=True)
    product = serializers.ListField(child=serializers.CharField())
    area = serializers.CharField(allow_blank=True)
    probabilityReason = serializers.CharField(source="probability_reason", allow_blank=True)
    participants = ParticipantSerializer(many=True)
    history = StageEventSerializer(many=True)
    leadIds = serializers.ListField(source="lead_ids", child=serializers.UUIDField())


class DealStateSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    pipeline = serializers.CharField()
    stage = serializers.CharField()
    outcome = serializers.ChoiceField(choices=("open", "won", "lost"))
    version = serializers.IntegerField(min_value=1)
    nextFollowUpOn = serializers.DateField(source="next_follow_up_on", allow_null=True)


class _Strict(serializers.Serializer):
    """Refuses unknown fields and non-integer versions."""
    commandId = serializers.UUIDField()
    expectedVersion = serializers.IntegerField(min_value=1)

    def to_internal_value(self, data):
        if not hasattr(data, "keys") or set(data.keys()) - set(self.fields):
            raise serializers.ValidationError({"non_field_errors": ["Unexpected field."]})
        if type(data.get("expectedVersion")) is not int:
            raise serializers.ValidationError({"expectedVersion": ["An integer version is required."]})
        return super().to_internal_value(data)


class LeadStatusSerializer(_Strict):
    # One status enum in the schema; "converted" is refused by the service (400): only convert sets it.
    status = serializers.ChoiceField(choices=LEAD_STATUSES)


class LeadMarkSerializer(_Strict):
    """What a person may say about a lead in production: answered, not a fit, spam, or new again."""
    status = serializers.ChoiceField(choices=("new", "contacted", "not_now", "spam"))


class LeadUnconvertSerializer(_Strict):
    """Take a conversion back, at the lead's version."""


class LeadAttachSerializer(_Strict):
    """Another inquiry of a person joins their open deal, at the lead's version."""
    contactId = serializers.UUIDField()
    dealId = serializers.UUIDField()


class LeadConvertSerializer(_Strict):
    contactId = serializers.UUIDField(allow_null=True, help_text="Null: a new person with the inquiry's own name, email and phone.")
    pipeline = serializers.SlugField(max_length=64)
    evidence = serializers.CharField(max_length=10_000)
    dealName = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    followUpOn = serializers.DateField(required=False, allow_null=True, default=None)


class StageMoveSerializer(_Strict):
    stage = serializers.SlugField(max_length=64)
    evidence = serializers.CharField(max_length=10_000)
    confirmFinal = serializers.BooleanField(required=False, default=False)


class StageUndoSerializer(_Strict):
    evidence = serializers.CharField(max_length=10_000)
    confirmFinal = serializers.BooleanField(required=False, default=False)


class FollowUpSerializer(_Strict):
    on = serializers.DateField(allow_null=True)


# Views ------------------------------------------------------------------------------------------------

def _path(*names):
    return [OpenApiParameter(n, OpenApiTypes.UUID, OpenApiParameter.PATH) for n in ("tenant_id", "project_id", *names)]


def _schema(operation_id, ok, *, path=(), query=(), request=None, conflict=False):
    responses = {200: ok, 400: list[str], 401: SalesErrorSerializer, 403: SalesErrorSerializer}
    if conflict:
        responses[409] = SalesErrorSerializer
    return extend_schema(tags=["crm"], operation_id=operation_id, parameters=[*_path(*path), *query],
                         request=request, responses=responses)


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class _SalesView(APIView):
    authentication_classes: ClassVar[list[type]] = [JWTAuthenticationWithLastLogin]
    permission_classes: ClassVar[list[type]] = [IsAuthenticated]
    renderer_classes: ClassVar[list[type]] = [JSONRenderer]
    schema = PathBasedAutoSchema()

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        patch_vary_headers(response, ("Authorization",))
        return response

    @staticmethod
    def reject_query(request, allowed=()):
        if set(request.query_params) - set(allowed) or any(
                len(request.query_params.getlist(n)) > 1 for n in request.query_params):
            raise ValidationError("Unexpected query parameter.")

    def run(self, request, work, **scope):
        """Do the scoped work, then re-verify the session before the transaction commits."""
        auth = request.successful_authenticator
        if type(auth) is not JWTAuthenticationWithLastLogin or router.db_for_read(get_user_model()) != ALIAS:
            raise PermissionDenied(UNAVAILABLE)
        raw = auth.get_raw_token(auth.get_header(request))
        actor_id = request.user.pk
        try:
            with transaction.atomic(using=ALIAS):
                result = work(actor_id=actor_id, **scope)
                if auth.get_user(auth.get_validated_token(raw)).pk != actor_id:
                    raise AuthenticationFailed("Authentication required.")
                return result
        except AccessUnavailable:
            raise PermissionDenied(UNAVAILABLE) from None
        except tuple(CONFLICTS) as exc:
            raise _Conflict(CONFLICTS[type(exc)]) from None
        except ValueError as exc:
            raise ValidationError(str(exc)) from None

    def command(self, request, serializer, work, out, **scope):
        self.reject_query(request)
        incoming = serializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        try:
            result = self.run(request, work, **scope, **incoming.validated_data)
        except _Conflict as exc:
            return Response({"detail": exc.detail}, status=409)
        return Response(out(result).data)


class _Conflict(Exception):
    def __init__(self, detail):
        super().__init__(detail)
        self.detail = detail


class SalesAccessView(_SalesView):
    @_schema("crm_sales_access", SalesAccessSerializer)
    def get(self, request, tenant_id, project_id):
        self.reject_query(request)
        access = self.run(request, get_sales_access, tenant_id=tenant_id, project_id=project_id)
        return Response(SalesAccessSerializer(access).data)


class LeadCollectionView(_SalesView):
    @_schema("crm_sales_leads", LeadPageSerializer, query=[
        OpenApiParameter("status", OpenApiTypes.STR, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("limit", OpenApiTypes.INT, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("after", OpenApiTypes.UUID, OpenApiParameter.QUERY, required=False)])
    def get(self, request, tenant_id, project_id):
        self.reject_query(request, {"status", "limit", "after"})
        raw_limit, after_text = request.query_params.get("limit", "50"), request.query_params.get("after")
        try:
            limit = int(raw_limit)
            after = UUID(after_text) if after_text is not None else None
        except (TypeError, ValueError):
            raise ValidationError("Invalid lead page.") from None
        if str(limit) != raw_limit or (after is not None and str(after) != after_text):
            raise ValidationError("Invalid lead page.")
        rows = self.run(request, list_leads, tenant_id=tenant_id, project_id=project_id,
                        status=request.query_params.get("status"), limit=limit, after_id=after)
        return Response(LeadPageSerializer({"leads": rows, "nextCursor": rows[-1].id if len(rows) == limit else None}).data)


class LeadDetailView(_SalesView):
    @_schema("crm_sales_lead", LeadDetailSerializer, path=("lead_id",))
    def get(self, request, tenant_id, project_id, lead_id):
        self.reject_query(request)
        return Response(LeadDetailSerializer(self.run(request, get_lead, tenant_id=tenant_id, project_id=project_id,
                                                      lead_id=lead_id)).data)


class LeadStatusView(_SalesView):
    serializer = LeadStatusSerializer

    @_schema("crm_sales_lead_status", LeadStateSerializer, path=("lead_id",), request=LeadStatusSerializer, conflict=True)
    def post(self, request, tenant_id, project_id, lead_id):
        def work(actor_id, commandId, expectedVersion, status, **scope):
            return set_lead_status(actor_id=actor_id, **scope, status=status, expected_version=expectedVersion,
                                   command_id=commandId)
        return self.command(request, self.serializer, work, LeadStateSerializer,
                            tenant_id=tenant_id, project_id=project_id, lead_id=lead_id)


class LeadMarkView(LeadStatusView):
    """The production form of the status command (`Deploy.lead_marks`): three marks, nothing else."""
    serializer = LeadMarkSerializer


class LeadConvertView(_SalesView):
    @_schema("crm_sales_lead_convert", LeadStateSerializer, path=("lead_id",), request=LeadConvertSerializer,
             conflict=True)
    def post(self, request, tenant_id, project_id, lead_id):
        def work(actor_id, commandId, expectedVersion, contactId, pipeline, evidence, dealName, followUpOn, **scope):
            return convert_lead(actor_id=actor_id, **scope, expected_version=expectedVersion, command_id=commandId,
                                contact_id=contactId, pipeline_key=pipeline, evidence=evidence, deal_name=dealName,
                                follow_up_on=followUpOn)
        return self.command(request, LeadConvertSerializer, work, LeadStateSerializer,
                            tenant_id=tenant_id, project_id=project_id, lead_id=lead_id)


class LeadAttachView(_SalesView):
    @_schema("crm_sales_lead_attach", LeadStateSerializer, path=("lead_id",), request=LeadAttachSerializer, conflict=True)
    def post(self, request, tenant_id, project_id, lead_id):
        def work(actor_id, commandId, expectedVersion, contactId, dealId, **scope):
            return attach_lead(actor_id=actor_id, **scope, expected_version=expectedVersion, command_id=commandId,
                               contact_id=contactId, deal_id=dealId)
        return self.command(request, LeadAttachSerializer, work, LeadStateSerializer,
                            tenant_id=tenant_id, project_id=project_id, lead_id=lead_id)


class LeadUnconvertView(_SalesView):
    @_schema("crm_sales_lead_unconvert", LeadStateSerializer, path=("lead_id",), request=LeadUnconvertSerializer, conflict=True)
    def post(self, request, tenant_id, project_id, lead_id):
        def work(actor_id, commandId, expectedVersion, **scope):
            return undo_convert(actor_id=actor_id, **scope, expected_version=expectedVersion, command_id=commandId)
        return self.command(request, LeadUnconvertSerializer, work, LeadStateSerializer,
                            tenant_id=tenant_id, project_id=project_id, lead_id=lead_id)


class BoardView(_SalesView):
    @_schema("crm_sales_board", BoardSerializer, query=[
        OpenApiParameter("pipeline", OpenApiTypes.STR, OpenApiParameter.QUERY, required=False)])
    def get(self, request, tenant_id, project_id):
        self.reject_query(request, {"pipeline"})
        board = self.run(request, get_board, tenant_id=tenant_id, project_id=project_id,
                         pipeline_key=request.query_params.get("pipeline"))
        return Response(BoardSerializer(board).data)


class DealTableView(_SalesView):
    """The deals table, not served yet: kept out of the published schema and every browser list
    until its independent gateway review; no host route calls it."""

    @extend_schema(exclude=True)
    def get(self, request, tenant_id, project_id):
        self.reject_query(request, {"pipeline", "q", "outcome", "limit", "after"})
        params = request.query_params
        raw_limit, after_text = params.get("limit", str(DEAL_TABLE_LIMIT)), params.get("after")
        try:
            limit = int(raw_limit)
            after = UUID(after_text) if after_text is not None else None
        except (TypeError, ValueError):
            raise ValidationError("Invalid deal page.") from None
        if str(limit) != raw_limit or (after is not None and str(after) != after_text):
            raise ValidationError("Invalid deal page.")
        table = self.run(request, list_deals, tenant_id=tenant_id, project_id=project_id,
                         pipeline_key=params.get("pipeline"), query=params.get("q", "").strip(),
                         outcome=params.get("outcome", "open"), limit=limit, after_id=after)
        return Response(DealTableSerializer(table).data)


class DealDetailView(_SalesView):
    @_schema("crm_sales_deal", DealDetailSerializer, path=("deal_id",))
    def get(self, request, tenant_id, project_id, deal_id):
        self.reject_query(request)
        return Response(DealDetailSerializer(self.run(request, get_deal_detail, tenant_id=tenant_id,
                                                      project_id=project_id, deal_id=deal_id)).data)


class DealStageView(_SalesView):
    @_schema("crm_sales_deal_stage", DealStateSerializer, path=("deal_id",), request=StageMoveSerializer, conflict=True)
    def post(self, request, tenant_id, project_id, deal_id):
        def work(actor_id, commandId, expectedVersion, stage, evidence, confirmFinal, **scope):
            return move_stage(actor_id=actor_id, **scope, stage_key=stage, evidence=evidence,
                              expected_version=expectedVersion, command_id=commandId, confirm_final=confirmFinal)
        return self.command(request, StageMoveSerializer, work, DealStateSerializer,
                            tenant_id=tenant_id, project_id=project_id, deal_id=deal_id)


class DealStageUndoView(_SalesView):
    @_schema("crm_sales_deal_stage_undo", DealStateSerializer, request=StageUndoSerializer, conflict=True,
             path=("deal_id",), query=[OpenApiParameter("change_id", OpenApiTypes.INT, OpenApiParameter.PATH)])
    def post(self, request, tenant_id, project_id, deal_id, change_id):
        def work(actor_id, commandId, expectedVersion, evidence, confirmFinal, deal_id, **scope):
            # The change must belong to the addressed deal; the service checks the project and the grant.
            if not StageChange.objects.using(ALIAS).filter(pk=scope["change_id"], deal_id=deal_id).exists():
                raise AccessUnavailable()
            return undo_stage_change(actor_id=actor_id, **scope, evidence=evidence, expected_version=expectedVersion,
                                     command_id=commandId, confirm_final=confirmFinal)
        return self.command(request, StageUndoSerializer, work, DealStateSerializer,
                            tenant_id=tenant_id, project_id=project_id, deal_id=deal_id, change_id=change_id)


class DealFollowUpView(_SalesView):
    @_schema("crm_sales_deal_follow_up", DealStateSerializer, path=("deal_id",), request=FollowUpSerializer,
             conflict=True)
    def put(self, request, tenant_id, project_id, deal_id):
        def work(actor_id, commandId, expectedVersion, on, **scope):
            return set_next_follow_up(actor_id=actor_id, **scope, on=on, expected_version=expectedVersion,
                                      command_id=commandId)
        return self.command(request, FollowUpSerializer, work, DealStateSerializer,
                            tenant_id=tenant_id, project_id=project_id, deal_id=deal_id)
