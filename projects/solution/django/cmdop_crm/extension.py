"""The CRM as an extension of another django-cfg project: `extensions = [CrmExtension(sales=True)]` in its DjangoConfig.

Imported with the config, before Django is set up: no models here. The project's own deployment (`api/`) does not use this class.
"""
from typing import Literal, Self
from uuid import UUID

from django_cfg import Extension, ExtensionRoute, ExtensionSecret
from pydantic import SecretStr, model_validator


class CrmExtension(Extension):
    name = "crm"
    distribution = "cmdop-crm"
    requires_djangocfg = ">=2.4.263,<3"
    user_attributes = ("pk", "is_active", "deleted_at", "updated_at", "tokens_valid_after", "email", "get_full_name")

    sales: bool = True
    calls: bool = False
    assistant: bool = False
    # The writes of Sales, each on top of the one before it.
    lead_marks: bool = False
    lead_convert: bool = False
    deal_moves: bool = False
    # The mail poller serves no requests; the lead intake answers its own three paths only. Sending mail is not offered to a host yet.
    role: Literal["web", "mail", "intake"] = "web"
    # Calls: the media server the browsers and Django reach, and the guest page. Without all three the section stays closed.
    livekit_url: str = ""
    livekit_api_url: str = ""
    meet_url: str = ""
    # The folder with the media server's `calls_livekit_key` and `calls_livekit_secret`.
    secrets_dir: str = "/run/secrets"
    # The project whose leads this intake process takes.
    intake_tenant: UUID | None = None
    intake_project: UUID | None = None

    @model_validator(mode="after")
    def _parts(self) -> Self:
        for part, needs in (("assistant", "sales"), ("lead_marks", "sales"), ("lead_convert", "lead_marks"), ("deal_moves", "lead_convert")):
            if getattr(self, part) and not getattr(self, needs):
                raise ValueError(f"{part} needs {needs}")
        if self.role == "intake" and not self.sales:
            raise ValueError("the intake role needs sales")
        if self.role == "intake" and not (self.intake_tenant and self.intake_project):
            raise ValueError("the intake role needs intake_tenant and intake_project")
        return self

    def apps(self):
        return ["cmdop_crm.access.apps.AccessConfig", "cmdop_crm.crm.CRMConfig", "cmdop_crm.crm.apps.contacts.apps.ContactsConfig",
                "cmdop_crm.communications.apps.CommunicationsConfig", "cmdop_crm.crm.apps.inquiry_contacts.apps.InquiryContactsConfig",
                *(["cmdop_crm.crm.apps.sales.apps.SalesConfig"] if self.sales else []),
                *(["cmdop_crm.crm.apps.assistant.apps.AssistantConfig"] if self.assistant else []),
                *(["cmdop_crm.calls.apps.CallsConfig"] if self.calls else [])]

    def routes(self):
        urls = {"web": "cmdop_crm.urls_web", "intake": "cmdop_crm.urls_intake"}.get(self.role)
        return [ExtensionRoute("", urls)] if urls else []

    def secrets(self):
        if self.role == "intake":
            return [ExtensionSecret("CRM_INTAKE_KEYS")]
        # The Web shows a letter's text only with the provider's key; without it the rest works.
        return [ExtensionSecret("CRM_NYLAS_API_KEY", required=self.role == "mail"),
                *([ExtensionSecret("CRM_ASSISTANT_WORKER_KEY")] if self.assistant and self.role == "web" else [])]

    def _read(self, name):
        return next((s.read() for s in self.secrets() if s.name == name), None)

    def setting(self, name, default=None):
        """The value that `api/settings/` keeps under this name in a deployment of our own. A name not offered to a host is off."""
        if name == "CRM_CALLS":
            urls = {"livekit_url": self.livekit_url, "api_url": self.livekit_api_url, "meet_url": self.meet_url}
            return {"enabled": self.calls and all(urls.values()), "secrets_dir": self.secrets_dir, **urls}
        if name == "CRM_NYLAS_API_KEY":
            return SecretStr(key) if (key := self._read(name)) else default
        if name == "CRM_ASSISTANT_RUNNER":
            return "cmdop_crm.crm.apps.assistant.queue.QueueRunner" if self.assistant else default
        if name == "CRM_ASSISTANT_WORKER_KEY":
            return self._read(name) or default
        if name == "CRM_INTAKE_KEYS":
            from cmdop_crm.crm.apps.sales.intake_keys import parse_keys

            return parse_keys(self.secret(name))
        return {"CRM_INTAKE_DOOR": self.role == "intake", "CRM_INTAKE_TENANT_ID": self.intake_tenant,
                "CRM_INTAKE_PROJECT_ID": self.intake_project}.get(name, default)
