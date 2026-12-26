from django.apps import AppConfig


class AccessConfig(AppConfig):
    name = "cmdop_crm.access"
    label = "crm_access"
    verbose_name = "CRM access"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import consumer  # noqa: F401  registers the one-consumer system check
