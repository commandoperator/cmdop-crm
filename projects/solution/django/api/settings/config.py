"""The base settings for tests and the integration stage: no environment files, no real provider, no production mode."""

import os

from django_cfg import AdminAccessConfig, DatabaseConfig, DjangoConfig, EmailConfig, TwoFactorConfig, set_current_config
from django_cfg.models.api import SpectacularConfig

from api.settings.integration import validate_secret, validate_targets

stage = os.environ.get("CRM_STAGE")
if stage not in {"integration", "test"}:
    raise RuntimeError("CRM_STAGE must explicitly select integration or test")

# The integration secret is supplied from the isolated runtime; tests are ephemeral.
secret_key = os.environ["CRM_SECRET_KEY"]
if stage == "integration":
    database_url = os.environ["CRM_DATABASE_URL"]
    redis_url = os.environ["CRM_REDIS_URL"]
    origin = os.environ["CRM_ORIGIN"]
    validate_targets(database_url, redis_url, origin)
    validate_secret(secret_key)
else:
    database_url = None
    redis_url = None
    origin = "http://localhost"

config = DjangoConfig(
    project_name="CRM",
    project_version="0.1.0",
    project_description="Synthetic integration only",
    env_mode="test" if stage == "test" else "development",
    debug=False,
    secret_key=secret_key,
    security_domains=["localhost", "127.0.0.1", "django"] if stage == "integration" else ["localhost", "127.0.0.1"],
    accept_subdomains=False,
    site_url=origin,
    api_url=origin,
    root_urlconf="api.urls",
    wsgi_application="api.wsgi.application",
    databases={"default": (
        DatabaseConfig.from_url(url=database_url, conn_max_age=0, conn_health_checks=False)
        if database_url else DatabaseConfig(engine="django.db.backends.sqlite3", name=":memory:")
    )},
    redis_url=redis_url,
    project_apps=[],
    # The base settings only offer the authenticator app. Production requires it (Deploy.second_factor).
    two_factor=TwoFactorConfig(enabled=True, enforcement="optional"),
    # The email + password grant is on beside the email-code sign-in. The framework throttles it and asks for the same
    # second factor.
    password_login=True,
    admin_access=AdminAccessConfig(enabled=False),
    # The inquiry contact and draft reads share single-value "state" choices. Name them, or
    # drf-spectacular resolves the collision with unstable hashed enum names in the generated client.
    spectacular=SpectacularConfig(enum_name_overrides={
        **SpectacularConfig().enum_name_overrides,
        "InquiryReadyStateEnum": [("ready", "ready")],
        "InquiryUnavailableStateEnum": [("unavailable", "unavailable")],
        # Lead status is used by several sales operations; one stable name in the generated client.
        "SalesLeadStatusEnum": [(v, v) for v in ("new", "contacted", "qualified", "not_now", "spam", "converted")],
        # The desk's obligations read.
        # Directory kind keeps its existing client name beside the obligation kind.
        "KindEnum": [("contact", "contact"), ("company", "company")],
        "ObligationKindEnum": [(v, v) for v in ("reply", "followup", "promised", "waiting")],
        "SourceCoverageEnum": [(v, v) for v in ("complete", "incomplete", "unavailable")],
        # Contact channels: a third `kind` beside directory and obligation kinds.
        "ChannelKindEnum": [("email", "email"), ("phone", "phone")],
        # Agent chat: run state, engine and approval decision, beside other `state` and `kind` enums.
        "AssistantRunStateEnum": [(v, v) for v in ("running", "answered", "stopped", "failed")],
        "AssistantEngineEnum": [("claude", "claude"), ("codex", "codex")],
        "AssistantRunnerEnum": [("ready", "ready"), ("unavailable", "unavailable")],
        "AssistantDecisionEnum": [("allow", "allow"), ("deny", "deny")],
        "AssistantFocusKindEnum": [(v, v) for v in ("contact", "deal", "lead", "thread")],
        # Calls: a room, and the answer to entering it.
        "QueueEnum": [(v, v) for v in ("reply", "waiting", "done", "automatic", "archived", "muted", "snoozed")],
        "CallQueueEnum": [(v, v) for v in ("live", "follow-up", "all")],
        "CallRoomStateEnum": [("open", "open"), ("closed", "closed")],
        "CallEnteredStateEnum": [("joined", "joined")],
        "CallSeatRoleEnum": [("host", "host"), ("guest", "guest")],
        "AssistantProposalKindEnum": [(v, v) for v in ("reply_draft", "follow_up_date", "stage_move", "note")],
    }),
    email=EmailConfig(backend="memory"),
    telegram=None,
    github_oauth=None,
    google_oauth=None,
    mcp=None,
    notion=None,
    payments=None,
)
set_current_config(config)
