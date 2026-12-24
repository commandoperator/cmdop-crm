from django.apps import AppConfig


class ConsumerConfig(AppConfig):
    """The {{name}} consumer layer. Owns its models and words; authorisation lives in the core."""

    name = "{{package}}"
    label = "{{label}}"
    verbose_name = "{{name}} CRM"
    # The workspace endpoint reports this ID to the deployment's Web profile.
    consumer_id = "{{consumer_id}}"
    lead_label = "Inquiry"
