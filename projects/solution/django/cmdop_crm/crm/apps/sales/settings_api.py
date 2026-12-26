"""Serializers for the Settings read of the deployment's configuration.

Read only: configuration is changed with `manage.py configure`. No view uses them yet, so the OpenAPI document is
unchanged; no HTTP route serves it yet.
"""
from rest_framework import serializers


class SchemaStageSerializer(serializers.Serializer):
    key = serializers.CharField()
    name = serializers.CharField()
    position = serializers.IntegerField()
    outcome = serializers.CharField()
    weight = serializers.IntegerField()
    ownerOnly = serializers.BooleanField(source="owner_only")
    contactType = serializers.CharField(source="contact_type")
    followUpDays = serializers.ListField(child=serializers.IntegerField(), source="follow_up_days")
    followUpEvery = serializers.IntegerField(source="follow_up_every", allow_null=True)
    archived = serializers.BooleanField()
    deals = serializers.IntegerField()
    afterSent = serializers.CharField(source="after_sent")
    afterReply = serializers.CharField(source="after_reply")


class SchemaPipelineSerializer(serializers.Serializer):
    key = serializers.CharField()
    name = serializers.CharField()
    followUpBands = serializers.JSONField(source="follow_up_bands")
    stages = SchemaStageSerializer(many=True)


class SchemaChoiceSerializer(serializers.Serializer):
    field = serializers.CharField()
    key = serializers.CharField()
    label = serializers.CharField()
    position = serializers.IntegerField()
    enabled = serializers.BooleanField()


class SchemaBrandSerializer(serializers.Serializer):
    key = serializers.CharField()
    name = serializers.CharField()
    sendingAddress = serializers.CharField(source="sending_address")


class SchemaSourceSerializer(serializers.Serializer):
    key = serializers.CharField()
    name = serializers.CharField()
    position = serializers.IntegerField()
    brand = serializers.CharField(allow_null=True)
    sender = serializers.CharField()
    replies = serializers.CharField()
    bcc = serializers.CharField()
    replyStandard = serializers.CharField(source="reply_standard")
    autopilot = serializers.BooleanField()
    enabled = serializers.BooleanField()
    excludedMarkets = serializers.ListField(child=serializers.CharField(), source="excluded_markets")
    pipelineKey = serializers.CharField(source="pipeline_key")


class SchemaChangeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    at = serializers.DateTimeField()
    who = serializers.CharField()
    by = serializers.ChoiceField(choices=("person", "configuration", "service"))
    subject = serializers.CharField()
    key = serializers.CharField()
    created = serializers.BooleanField()
    changes = serializers.JSONField()
    reversesId = serializers.IntegerField(source="reverses_id", allow_null=True)
    undone = serializers.BooleanField()


class SchemaSerializer(serializers.Serializer):
    pipelines = SchemaPipelineSerializer(many=True)
    choices = SchemaChoiceSerializer(many=True)
    brands = SchemaBrandSerializer(many=True)
    sources = SchemaSourceSerializer(many=True)
    changes = SchemaChangeSerializer(many=True)
