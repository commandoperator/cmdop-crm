"""The lead intake process: one signed POST from the business's own backend, on a private network.

It has its own database role, which may hand a lead to its one project and reads no table, and only the secrets it needs: no
sign-in, no SMTP, no mailbox. It exists only where the deployment names `intake_db_user`.
"""
import os
import secrets
from pathlib import Path

from django_cfg import AdminAccessConfig, DatabaseConfig, DjangoConfig, EdgeConfig, set_current_config

from api.settings.deploy import current

if os.environ.get("CRM_STAGE") != "production":
    raise RuntimeError("The lead intake requires CRM_STAGE=production")
deploy = current()
_role = os.environ.get("CRM_INTAKE_DB_USER") or deploy.intake_db_user  # a second project has a process and a role of its own
if not deploy.intake_db_user:
    raise RuntimeError("This deployment has no lead intake (Deploy.intake_db_user)")
_password = Path("/run/secrets/intake_db_password").read_text().rstrip("\n")
if len(_password.strip()) < 16:
    raise ValueError("Incomplete lead intake secret: intake_db_password")

config = DjangoConfig(
    project_name=f"{deploy.project_name} lead intake",
    project_version="0.1.0",
    env_mode="production",
    debug=False,
    site_url=deploy.site_url,
    api_url=deploy.site_url,
    # The sender calls it by its container name on the private bridge.
    security_domains=[os.environ["CRM_INTAKE_HOST"]],
    accept_subdomains=False,
    edge=EdgeConfig(trust="none"),
    # It keeps no session and signs nothing: a per-process key is enough.
    secret_key=secrets.token_urlsafe(64),
    databases={"default": DatabaseConfig(
        engine="django.db.backends.postgresql", host=deploy.db_host, port=5432,
        name=deploy.db_name, user=_role, password=_password,
    )},
    redis_url=deploy.redis_url,
    password_login=False,
    admin_access=AdminAccessConfig(enabled=False),
    root_urlconf="api.intake_urls",
    project_apps=deploy.project_apps(),
)
set_current_config(config)
locals().update(config.get_all_settings())
# Plain HTTP inside the private bridge; the signature covers the content. No proxy stands in front.
SECURE_SSL_REDIRECT = False

from uuid import UUID  # noqa: E402

CRM_INTAKE_TENANT_ID, CRM_INTAKE_PROJECT_ID = (UUID(os.environ[k]) for k in ("CRM_INTAKE_TENANT_ID", "CRM_INTAKE_PROJECT_ID"))
from cmdop_crm.crm.apps.sales.intake_keys import read_keys  # noqa: E402

CRM_INTAKE_KEYS = read_keys("/run/secrets/lead_intake_keys")
CRM_INTAKE_DOOR = True
