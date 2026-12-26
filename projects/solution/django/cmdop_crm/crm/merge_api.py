"""Duplicates of one person: see, review, merge and undo. The engine is merge.py."""
from django.db import transaction
from django.utils.decorators import method_decorator
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from cmdop_crm.access.services import ALIAS, AccessUnavailable

from .apps.contacts.api import DirectoryErrorSerializer, _DirectoryView, _StrictSerializer
from .apps.contacts.services import CommandConflict, VersionConflict
from .merge import MergeBlocked, merge_contacts, person_duplicates, review_merge, undo_pair


class SharedSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=("email", "phone", "name"))
    value = serializers.CharField()


class DuplicateSerializer(serializers.Serializer):
    def to_representation(self, row):
        return super().to_representation({"id": row.id, "name": row.name, "shared": [dict(kind=kind, value=value) for kind, value in row.shared]})

    id = serializers.UUIDField()
    name = serializers.CharField()
    shared = SharedSerializer(many=True)


class PastMergeSerializer(serializers.Serializer):
    id = serializers.IntegerField(min_value=1)
    mergedId = serializers.UUIDField(source="merged_id")
    mergedName = serializers.CharField(source="merged_name")
    at = serializers.DateTimeField()
    undo = serializers.ChoiceField(choices=("ready", "undone", "changed", "not_allowed"))


class PersonDuplicatesSerializer(serializers.Serializer):
    contactId = serializers.UUIDField(source="contact_id")
    people = DuplicateSerializer(many=True)
    merges = PastMergeSerializer(many=True)
    mayMerge = serializers.BooleanField(source="may_merge")


class MergeSideSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    emails = serializers.ListField(child=serializers.CharField())
    phones = serializers.ListField(child=serializers.CharField())
    companies = serializers.ListField(child=serializers.CharField())
    doNotContact = serializers.BooleanField(source="do_not_contact")


class MergeReviewSerializer(serializers.Serializer):
    survivor = MergeSideSerializer()
    merged = MergeSideSerializer()
    deals = serializers.IntegerField(min_value=0)
    leads = serializers.IntegerField(min_value=0)
    notes = serializers.IntegerField(min_value=0)
    otherProjects = serializers.IntegerField(source="other_projects", min_value=0)
    blocked = serializers.ChoiceField(choices=("none", "do_not_contact", "other_project", "not_allowed"))


class MergeCommandSerializer(_StrictSerializer):
    commandId = serializers.UUIDField()


class MergeUndoSerializer(_StrictSerializer):
    undo = serializers.BooleanField()


class MergeStateSerializer(serializers.Serializer):
    survivorId = serializers.UUIDField(source="survivor_id")
    mergedId = serializers.UUIDField(source="merged_id")
    undone = serializers.BooleanField()


class MergeRefusalSerializer(serializers.Serializer):
    detail = serializers.CharField()
    reason = serializers.ChoiceField(choices=("do_not_contact",))


_IDS = [OpenApiParameter(name, OpenApiTypes.UUID, OpenApiParameter.PATH) for name in ("tenant_id", "project_id", "record_id")]
_PAIR = [*_IDS, OpenApiParameter("other_id", OpenApiTypes.UUID, OpenApiParameter.PATH)]
_ERRORS = {400: list[str], 401: DirectoryErrorSerializer, 403: DirectoryErrorSerializer}
_WRITES = {**_ERRORS, 409: DirectoryErrorSerializer, 422: MergeRefusalSerializer}


def _write(view, request, command, **arguments):
    auth, raw, actor_id = view.current_session(request)
    try:
        with transaction.atomic(using=ALIAS):
            result = command(actor_id=actor_id, **arguments)
            view.verify_session(auth, raw, actor_id)
    except AccessUnavailable:
        raise PermissionDenied("Directory unavailable.") from None
    except (CommandConflict, VersionConflict):
        return Response({"detail": "Changed since; look at both people again."}, status=409)
    except MergeBlocked as blocked:
        return Response({"detail": "These two cannot be merged now.", "reason": str(blocked)}, status=422)
    except ValueError as exc:
        raise ValidationError(str(exc)) from None
    return Response(MergeStateSerializer(result).data)


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class PersonDuplicatesView(_DirectoryView):
    """GET the people who may be the same person, and what was merged into this one."""
    http_method_names = ["get"]

    def get(self, request, tenant_id, project_id, record_id):
        self.reject_query(request)
        return Response(PersonDuplicatesSerializer(self.scoped_read(
            request, person_duplicates, tenant_id=tenant_id, project_id=project_id, contact_id=record_id)).data)

    get = extend_schema(tags=["crm"], operation_id="crm_directory_duplicates", parameters=_IDS,
                        responses={200: PersonDuplicatesSerializer, **_ERRORS})(get)


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class PersonMergeView(_DirectoryView):
    """GET what merging the other person into this one would do; POST does it."""
    http_method_names = ["get", "post"]

    def get(self, request, tenant_id, project_id, record_id, other_id):
        self.reject_query(request)
        try:
            return Response(MergeReviewSerializer(self.scoped_read(
                request, review_merge, tenant_id=tenant_id, project_id=project_id, survivor_id=record_id, merged_id=other_id)).data)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None

    def post(self, request, tenant_id, project_id, record_id, other_id):
        self.reject_query(request)
        incoming = MergeCommandSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        return _write(self, request, merge_contacts, tenant_id=tenant_id, project_id=project_id, survivor_id=record_id, merged_id=other_id,
                      command_id=incoming.validated_data["commandId"])

    get = extend_schema(tags=["crm"], operation_id="crm_directory_merge_review", parameters=_PAIR,
                        responses={200: MergeReviewSerializer, **_ERRORS})(get)
    post = extend_schema(tags=["crm"], operation_id="crm_directory_merge", parameters=_PAIR, request=MergeCommandSerializer,
                         responses={200: MergeStateSerializer, **_WRITES})(post)


@method_decorator(transaction.non_atomic_requests(using=ALIAS), name="dispatch")
class PersonMergeUndoView(_DirectoryView):
    """POST: take the merge of these two apart again, while nothing it moved has changed."""
    http_method_names = ["post"]

    def post(self, request, tenant_id, project_id, record_id, other_id):
        self.reject_query(request)
        MergeUndoSerializer(data=request.data).is_valid(raise_exception=True)
        if request.data["undo"] is not True:
            raise ValidationError("Only true undoes a merge.")
        return _write(self, request, undo_pair, tenant_id=tenant_id, project_id=project_id, survivor_id=record_id, merged_id=other_id)

    post = extend_schema(tags=["crm"], operation_id="crm_directory_merge_undo", parameters=_PAIR, request=MergeUndoSerializer,
                         responses={200: MergeStateSerializer, **_WRITES})(post)
