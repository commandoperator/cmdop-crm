"""Production Web and Django-CFG accounts for the chosen deployment."""
import os
from pathlib import Path

from django_cfg import (
    AdminAccessConfig, AnalyticsConfig, DatabaseConfig, DjangoConfig, EmailConfig, GoogleOAuthConfig,
    JWTConfig, RegistrationConfig, TwoFactorConfig, set_current_config,
)

from api.settings.deploy import current
from cmdop_crm.access.registration import invited_hashes

if os.environ.get("CRM_STAGE") != "production":
    raise RuntimeError("Production Web requires CRM_STAGE=production")


def read_secret(name, minimum):
    value = (Path("/run/secrets") / name).read_text().rstrip("\n")
    if len(value.strip()) < minimum:
        raise ValueError(f"Incomplete production Web secret: {name}")
    return value


def google_oauth():
    """Google sign-in exists only where both client files are mounted; one without the other stops the start."""
    names = ("google_oauth_client_id", "google_oauth_client_secret")
    if not any((Path("/run/secrets") / name).exists() for name in names):
        return None
    client_id, client_secret = (read_secret(name, 1) for name in names)
    return GoogleOAuthConfig(client_id=client_id, client_secret=client_secret)


invited_hashes(os.environ.get("CRM_INVITED_SHA256", ""))  # a malformed list stops the start, not a sign-in
smtp_port = int(os.environ.get("CRM_SMTP_PORT", "465"))
deploy = current()



class Config(DjangoConfig):
    jwt: JWTConfig | None = None  # django-cfg reads this field only where a project declares it


config = Config(
    project_name=deploy.project_name,
    project_version="0.1.0",
    env_mode="production",
    debug=False,
    site_url=deploy.site_url,
    api_url=deploy.site_url,
    security_domains=deploy.security_domains("web"),
    accept_subdomains=False,
    secret_key=read_secret("django_secret", 50),
    databases={"default": DatabaseConfig(
        engine="django.db.backends.postgresql", host=deploy.db_host, port=5432,
        name=deploy.db_name, user=deploy.db_users["web"], password=read_secret("db_password", 16),
    )},
    redis_url=deploy.redis_url,
    # An installation without a Google client signs people in with a code by mail only.
    google_oauth=google_oauth(),
    # The Web role handles accounts but cannot create analytics sites or write login attribution.
    analytics=AnalyticsConfig(store_user_id=False),
    password_login=False,
    # `required` gives no token before the first right code of the app (django-cfg 2.4.231).
    two_factor=TwoFactorConfig(enforcement="required" if deploy.second_factor else "optional"),
    # A copied access token dies within half an hour; a session ends two weeks after the sign-in.
    # The refresh token stays the same: with rotation one lost answer (a train, a closed laptop) signs the person out.
    # `logout_all --email` ends everything of one person at once. Without the second factor SimpleJWT's 5 minutes and one day stay.
    jwt=JWTConfig(access_token_lifetime_minutes=30, refresh_token_lifetime_days=14, rotate_refresh_tokens=False) if deploy.second_factor else None,
    # A CRM is for its staff: strangers get the same answer to a code request, no email and no account.
    registration=RegistrationConfig(mode="closed", is_invited="cmdop_crm.access.registration.is_invited"),
    # The production Web serves no Django admin: the Web gateway exposes only reviewed operations,
    # and the backend network must not offer an admin either (django_cfg.W011/W013).
    admin_access=AdminAccessConfig(enabled=False),
    email=EmailConfig(
        backend="smtp", host=os.environ["CRM_SMTP_HOST"],
        port=smtp_port, use_ssl=smtp_port == 465, use_tls=smtp_port != 465,
        username=read_secret("smtp_username", 1), password=read_secret("smtp_password", 1),
        default_from=os.environ["CRM_EMAIL_FROM"],
    ),
    root_urlconf="api.production_web_urls",
    project_apps=deploy.project_apps(),
)
set_current_config(config)
locals().update(config.get_all_settings())

if deploy.second_factor:
    # The mailed code is often the only first door. Six digits make a guess hopeless, and a day's limit of 100 wrong codes
    # instead of 15 makes it harder for a stranger to lock a person out. `otp_reset_throttle --email` ends such a pause.
    OTP_CODE_LENGTH = 6
    OTP_DAILY_WRONG_TRIES = 100

# Live thread reads: the provider key is mounted only when mail is planned.
_nylas_key = Path("/run/secrets/nylas_api_key")
if _nylas_key.exists():
    from pydantic import SecretStr
    CRM_NYLAS_API_KEY = SecretStr(read_secret("nylas_api_key", 16).strip())

if deploy.assistant:
    # The worker in its own container proves itself with this key and holds nothing else of the CRM.
    CRM_ASSISTANT_RUNNER = "cmdop_crm.crm.apps.assistant.queue.QueueRunner"
    CRM_ASSISTANT_WORKER_KEY = read_secret("assistant_worker_key", 32).strip()

if deploy.calls:
    # The section opens when the plan names all three addresses and mounts the media server's key (cmdop_crm/calls/conf.py checks each).
    # No spool is named, so nothing is recorded.
    _calls = {name: os.environ.get(f"CRM_CALLS_{name.upper()}", "") for name in ("livekit_url", "api_url", "meet_url")}
    CRM_CALLS = {"enabled": all(_calls.values()), **_calls}

# Files clients send: off until the deployment names its files origin and mounts the files
# service secret; then the link and the redemption routes answer.
CRM_FILES_ORIGIN = os.environ.get("CRM_FILES_ORIGIN") or None
if CRM_FILES_ORIGIN and not (CRM_FILES_ORIGIN.startswith("https://") and CRM_FILES_ORIGIN.count("/") == 2):
    raise ValueError("CRM_FILES_ORIGIN must be an https origin without a path")
_files_secret = Path("/run/secrets/crm_files_secret")
if CRM_FILES_ORIGIN and _files_secret.exists():
    from pydantic import SecretStr
    CRM_FILES_SERVICE_SECRET = SecretStr(read_secret("crm_files_secret", 32).strip())

# Review, confirmation and receipt routes exist only with the protected host file; without it they 404.
from cmdop_crm.communications.review_host_config import review_host_from_file  # noqa: E402

_review_host = review_host_from_file(Path("/run/secrets/crm_review_host"), key_file=_nylas_key)
if _review_host is not None:
    CRM_MAIL_REVIEW_HOST = _review_host

# Confirming a reply also needs the stage owner's admission: a pin named by the signed plan. Without it every confirmation is closed.
from cmdop_crm.communications.effect_admission_config import effect_admission_from_file  # noqa: E402

_effects = effect_admission_from_file(Path("/run/secrets/crm_effect_admission"), role="web",
                                      sha256=os.environ.get("CRM_EFFECT_ADMISSION_SHA256", ""), target=DATABASES["default"])  # noqa: F821
if _effects is not None:
    CRM_MAIL_EFFECT_ADMISSION = _effects
