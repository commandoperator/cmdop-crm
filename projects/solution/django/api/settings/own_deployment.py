"""An example deployment: change these values, or choose another one with `api.settings.deploy.use()` (projects/instance)."""
from api.settings.deploy import Deploy

OWN = Deploy(
    host="crm.localhost",
    project_name="Example CRM",
    django_service="example-crm-django",
    db_host="example-crm-postgres",
    db_name="example_crm",
    db_users={"web": "example_crm_web", "mail": "example_crm_mail", "send": "example_crm_send"},
    redis_url="redis://example-crm-cache:6379/0",
    sales=True,
    lead_marks=True,
)
