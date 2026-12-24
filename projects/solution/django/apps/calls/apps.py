from django.apps import AppConfig


class CallsConfig(AppConfig):
    """Video calls with clients : rooms, seats and join tokens. Media lives in LiveKit, not here."""

    name = "apps.calls"
    label = "crm_calls"
    verbose_name = "CRM calls"
    default_auto_field = "django.db.models.BigAutoField"
