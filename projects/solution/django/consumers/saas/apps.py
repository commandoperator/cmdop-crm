from django.apps import AppConfig


class SaaSConfig(AppConfig):
    name = "consumers.saas"
    label = "crm_saas"
    verbose_name = "SaaS CRM"

    # Project vocabulary owned by this installation; authorisation lives in core.
    # The consumer this app makes the deployment; the web profile with the same id must serve it.
    consumer_id = "saas"
    project_kind = "software_product"
    lead_label = "Product inquiry"
