from django.apps import AppConfig


class SalesConfig(AppConfig):
    name = "cmdop_crm.crm.apps.sales"
    label = "crm_sales"
    verbose_name = "CRM leads and deals"
    default_auto_field = "django.db.models.BigAutoField"
