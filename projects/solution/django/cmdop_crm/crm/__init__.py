"""Explicit CRMConfig lives here because the apps/ child package occupies apps.py's name."""
from django.apps import AppConfig


class CRMConfig(AppConfig):
    name = "cmdop_crm.crm"
    verbose_name = "CRM"

    def ready(self):
        from . import admin  # noqa: F401
