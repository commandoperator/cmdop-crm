"""The deployment facts the production settings need: which host, which database, which consumer apps.

An instance's own settings module chooses its deployment with `use()` before importing a production settings module:

    from api.settings.deploy import Deploy, use
    use(Deploy(host="crm.example.com", ...))
    from api.settings.production_web import *  # noqa

A repository that is itself deployed names its deployment as `OWN` in `api/settings/own_deployment.py`. Without either, the
production settings do not start: no business is a default.

No secret lives here; secrets stay files under /run/secrets, read by the settings modules.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from importlib import import_module
from importlib.util import find_spec

CORE_APPS = (
    "cmdop_crm.access.apps.AccessConfig",
    "cmdop_crm.crm.CRMConfig",
    "cmdop_crm.crm.apps.contacts.apps.ContactsConfig",
    "cmdop_crm.communications.apps.CommunicationsConfig",
    "cmdop_crm.crm.apps.inquiry_contacts.apps.InquiryContactsConfig",
)
# Leads, pipelines and deals. A deployment turns them on with `sales`; production serves them read only.
SALES_APP = "cmdop_crm.crm.apps.sales.apps.SalesConfig"
# The assistant (cmdop_crm.crm.apps.assistant.queue). A deployment turns it on with `assistant`; its engine runs in another container.
ASSISTANT_APP = "cmdop_crm.crm.apps.assistant.apps.AssistantConfig"
# Video calls (cmdop_crm.calls). A deployment turns the section on with `calls`; without a media server it stays closed.
CALLS_APP = "cmdop_crm.calls.apps.CallsConfig"
ROLES = ("web", "mail", "send")
_HOST = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_SERVICE = re.compile(r"^[a-z][a-z0-9_-]{1,62}$")
_DB = re.compile(r"^[a-z][a-z0-9_]{1,62}$")


@dataclass(frozen=True)
class Deploy:
    """One business's production deployment. Every field is required: an instance never inherits SaaS values."""

    host: str
    project_name: str
    django_service: str
    db_host: str
    db_name: str
    db_users: dict = field(hash=False)
    redis_url: str
    consumer_apps: tuple = ()
    sales: bool = False
    # The one Sales write of production: a person marks a lead contacted, not now or spam. provision.py grants its columns.
    lead_marks: bool = False
    # A person turns a lead into a contact and a deal, and takes that back. Needs lead_marks; provision.py grants its columns.
    lead_convert: bool = False
    # A person moves a deal to another stage, also to won or lost, takes a move back and sets its next day. Needs lead_convert.
    deal_moves: bool = False
    # Everybody sets up an authenticator app at the first sign-in, and mailed codes have six digits. Off only by name.
    second_factor: bool = True
    # The database role of the lead intake process. Empty: this deployment takes no leads from its site (production_intake).
    intake_db_user: str = ""
    # The chat with an agent beside the CRM's pages. Needs the worker's key and container.
    assistant: bool = False
    # Staff start a call and invite a person by a personal link. Needs a media server and the guest page beside it (CRM_CALLS_*).
    calls: bool = False

    def __post_init__(self):
        if not _HOST.match(self.host):
            raise ValueError(f"Deploy.host must be a lowercase host name, not {self.host!r}")
        if not self.project_name.strip() or len(self.project_name) > 80:
            raise ValueError("Deploy.project_name is required")
        if not (_SERVICE.match(self.django_service) and _SERVICE.match(self.db_host)):
            raise ValueError("Deploy.django_service and db_host are container names")
        if not _DB.match(self.db_name):
            raise ValueError("Deploy.db_name is a PostgreSQL name")
        if set(self.db_users) != set(ROLES) or not all(_DB.match(str(u)) for u in self.db_users.values()):
            raise ValueError(f"Deploy.db_users names one database role for each of {ROLES}")
        if len(set(self.db_users.values())) != len(ROLES):
            raise ValueError("Deploy.db_users: each process has its own database role")
        if not self.redis_url.startswith("redis://"):
            raise ValueError("Deploy.redis_url is a redis:// URL")
        if type(self.consumer_apps) is not tuple or any(
                type(a) is not str or not a or a in CORE_APPS or a.startswith(("cmdop_crm.", "api.")) for a in self.consumer_apps):
            raise ValueError("Deploy.consumer_apps names the deployment's own apps, outside the core packages")
        if type(self.sales) is not bool:
            raise ValueError("Deploy.sales is true or false")
        if type(self.lead_marks) is not bool or (self.lead_marks and not self.sales):
            raise ValueError("Deploy.lead_marks is true or false, and needs sales")
        if type(self.lead_convert) is not bool or (self.lead_convert and not self.lead_marks):
            raise ValueError("Deploy.lead_convert is true or false, and needs lead_marks")
        if type(self.deal_moves) is not bool or (self.deal_moves and not self.lead_convert):
            raise ValueError("Deploy.deal_moves is true or false, and needs lead_convert")
        if type(self.second_factor) is not bool:
            raise ValueError("Deploy.second_factor is true or false")
        if type(self.intake_db_user) is not str or (self.intake_db_user and not (
                self.sales and _DB.match(self.intake_db_user) and self.intake_db_user not in self.db_users.values())):
            raise ValueError("Deploy.intake_db_user is a database role of its own, and needs sales")

        if type(self.assistant) is not bool or (self.assistant and not self.sales):
            raise ValueError("Deploy.assistant is true or false, and needs sales")
        if type(self.calls) is not bool:
            raise ValueError("Deploy.calls is true or false")

    @property
    def site_url(self) -> str:
        return f"https://{self.host}"

    def project_apps(self) -> list:
        return [*CORE_APPS, *([SALES_APP] if self.sales else []), *([ASSISTANT_APP] if self.assistant else []),
                *([CALLS_APP] if self.calls else []), *self.consumer_apps]

    def security_domains(self, role: str) -> list:
        if role not in ROLES:
            raise ValueError(f"unknown role {role!r}")
        # Only the web process serves requests from the gateway's container name as well as the public host.
        return [self.django_service, self.host] if role == "web" else [self.host]


_chosen: Deploy | None = None


def use(deploy: Deploy) -> None:
    """An instance chooses its deployment once, before a production settings module is imported."""
    global _chosen
    if type(deploy) is not Deploy:
        raise TypeError("use() takes a Deploy")
    if _chosen is not None and _chosen != deploy:
        raise RuntimeError("the deployment was already chosen in this process")
    _chosen = deploy


def current() -> Deploy:
    if _chosen is not None:
        return _chosen
    if find_spec("api.settings.own_deployment") is None:
        raise RuntimeError("No deployment was chosen: call api.settings.deploy.use(Deploy(...)) first")
    return import_module("api.settings.own_deployment").OWN
