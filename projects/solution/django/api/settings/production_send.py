"""The production mail send worker: its own database role and only the secrets it needs (no sign-in, no SMTP).

The review host comes from the protected `crm_review_host` file, exactly as on the Web; without it the worker stays
idle. Effect admission comes from the stage owner's pin (`effect_admission_config`), named by the signed plan: without it
every dispatch is declined before the provider is called.
"""
import os
import secrets
from pathlib import Path

from django_cfg import AdminAccessConfig, CacheConfig, DatabaseConfig, DjangoConfig, set_current_config

from api.settings.deploy import current

if os.environ.get("CRM_STAGE") != "production":
    raise RuntimeError("The production mail send worker requires CRM_STAGE=production")


def read_secret(name, minimum):
    value = (Path("/run/secrets") / name).read_text().rstrip("\n")
    if len(value.strip()) < minimum:
        raise ValueError(f"Incomplete production send secret: {name}")
    return value


deploy = current()
config = DjangoConfig(
    project_name=f"{deploy.project_name} mail sender",
    project_version="0.1.0",
    env_mode="production",
    debug=False,
    site_url=deploy.site_url,
    api_url=deploy.site_url,
    security_domains=deploy.security_domains("send"),
    accept_subdomains=False,
    # It serves no request and keeps no session: a per-process key is enough.
    secret_key=secrets.token_urlsafe(64),
    databases={"default": DatabaseConfig(
        engine="django.db.backends.postgresql", host=deploy.db_host, port=5432,
        name=deploy.db_name, user=deploy.db_users["send"], password=read_secret("send_db_password", 16),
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

from cmdop_crm.communications.review_host_config import review_host_from_file  # noqa: E402

_review_host = review_host_from_file(Path("/run/secrets/crm_review_host"), key_file=Path("/run/secrets/nylas_api_key"))
if _review_host is not None:
    CRM_MAIL_REVIEW_HOST = _review_host

from cmdop_crm.communications.effect_admission_config import effect_admission_from_file  # noqa: E402

_effects = effect_admission_from_file(Path("/run/secrets/crm_effect_admission"), role="send",
                                      sha256=os.environ.get("CRM_EFFECT_ADMISSION_SHA256", ""), target=DATABASES["default"])  # noqa: F821
if _effects is not None:
    CRM_MAIL_EFFECT_ADMISSION = _effects
LOGGING = {"version": 1, "disable_existing_loggers": False,
           "handlers": {"console": {"class": "logging.StreamHandler"}},
           "loggers": {"crm.mailsend": {"handlers": ["console"], "level": "INFO", "propagate": False}}}
