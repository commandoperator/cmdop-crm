"""The production mail poller: its own database role and only the secrets it needs (no sign-in, no SMTP)."""
import os
import secrets
from pathlib import Path

from django_cfg import AdminAccessConfig, CacheConfig, DatabaseConfig, DjangoConfig, EdgeConfig, set_current_config

from api.settings.deploy import current

if os.environ.get("CRM_STAGE") != "production":
    raise RuntimeError("The production mail poller requires CRM_STAGE=production")


def read_secret(name, minimum):
    value = (Path("/run/secrets") / name).read_text().rstrip("\n")
    if len(value.strip()) < minimum:
        raise ValueError(f"Incomplete production mail secret: {name}")
    return value


deploy = current()
config = DjangoConfig(
    project_name=f"{deploy.project_name} mail poller",
    project_version="0.1.0",
    env_mode="production",
    debug=False,
    site_url=deploy.site_url,
    api_url=deploy.site_url,
    security_domains=deploy.security_domains("mail"),
    accept_subdomains=False,
    # This process accepts no HTTP traffic. It needs neither proxy headers nor the stored edge ranges.
    edge=EdgeConfig(trust="none"),
    # It serves no request and keeps no session: a per-process key is enough.
    secret_key=secrets.token_urlsafe(64),
    databases={"default": DatabaseConfig(
        engine="django.db.backends.postgresql", host=deploy.db_host, port=5432,
        name=deploy.db_name, user=deploy.db_users["mail"], password=read_secret("mail_db_password", 16),
    )},
    # One process that shares nothing through the cache: its own memory is enough, and it gets no Redis address.
    cache_default=CacheConfig(backend_override="django.core.cache.backends.locmem.LocMemCache"),
    password_login=False,
    admin_access=AdminAccessConfig(enabled=False),
    root_urlconf="api.production_web_urls",
    project_apps=deploy.project_apps(),
)
set_current_config(config)
locals().update(config.get_all_settings())
LOGGING = {"version": 1, "disable_existing_loggers": False,
           "handlers": {"console": {"class": "logging.StreamHandler"}},
           "loggers": {"crm.mailpoll": {"handlers": ["console"], "level": "INFO", "propagate": False}}}
