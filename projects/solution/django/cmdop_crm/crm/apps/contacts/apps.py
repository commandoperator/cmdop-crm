from django.apps import AppConfig


class ContactsConfig(AppConfig):
    name = "cmdop_crm.crm.apps.contacts"
    label = "crm_contacts"
    verbose_name = "CRM contacts and companies"
    default_auto_field = "django.db.models.BigAutoField"
