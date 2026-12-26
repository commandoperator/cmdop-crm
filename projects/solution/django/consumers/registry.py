"""Explicit first-party Django composition for local CRM development profiles."""
_COMMON_APPS = (
    "cmdop_crm.access.apps.AccessConfig",
    "cmdop_crm.crm.CRMConfig",
    "cmdop_crm.crm.apps.contacts.apps.ContactsConfig",
    "cmdop_crm.crm.apps.sales.apps.SalesConfig",
    "cmdop_crm.crm.apps.assistant.apps.AssistantConfig",
    # Development and tests only until the owner switches calls on for a deployment;
    # production composition (api/settings/deploy.py CORE_APPS) does not list it.
    "cmdop_crm.calls.apps.CallsConfig",
)
_CONSUMER_APPS = {
    "core": (),
    "saas": ("consumers.saas.apps.SaaSConfig",),
}


def project_apps_for(profile, *, include_inquiry_contacts=True):
    if profile not in _CONSUMER_APPS:
        raise ValueError("CRM_DEV_PROFILE must select core or saas")
    apps = [*_COMMON_APPS, *_CONSUMER_APPS[profile]]
    if include_inquiry_contacts:
        apps.extend(("cmdop_crm.communications.apps.CommunicationsConfig",
                     "cmdop_crm.crm.apps.inquiry_contacts.apps.InquiryContactsConfig"))
    return apps


def instance_apps(consumer_apps, *, include_inquiry_contacts=True):
    """Core apps plus an instance's own consumer apps. The instance names its apps; core imports none."""
    consumer_apps = tuple(consumer_apps)
    if not consumer_apps or any(type(a) is not str or not a or a.startswith(("cmdop_crm.", "api.", "consumers."))
                                for a in consumer_apps):
        raise ValueError("an instance names its own consumer apps, outside the core packages")
    apps = [*_COMMON_APPS, *consumer_apps]
    if include_inquiry_contacts:
        apps.extend(("cmdop_crm.communications.apps.CommunicationsConfig",
                     "cmdop_crm.crm.apps.inquiry_contacts.apps.InquiryContactsConfig"))
    return apps


def instance_test_config(consumer_apps, *, include_inquiry_contacts=True):
    """The network-free test composition for an instance: the core's test baseline with the instance's apps."""
    from django_cfg import DjangoConfig, OpenAPIClientConfig, OpenAPIGroupConfig
    from api.settings.config import config as baseline

    class InstanceConfig(DjangoConfig):
        openapi_client: OpenAPIClientConfig

    return InstanceConfig(
        **baseline.model_dump(include=set(type(baseline).model_fields) - {"project_apps", "openapi_client"}),
        project_apps=instance_apps(consumer_apps, include_inquiry_contacts=include_inquiry_contacts),
        openapi_client=OpenAPIClientConfig(
            enabled=True,
            groups=[OpenAPIGroupConfig(name="crm", title="CRM", apps=["cmdop_crm.crm"])],
        ),
    )


def development_config(profile, *, include_inquiry_contacts=True):
    from django_cfg import DjangoConfig, OpenAPIClientConfig, OpenAPIGroupConfig
    from api.settings.config import config as baseline

    class DevelopmentConfig(DjangoConfig):
        openapi_client: OpenAPIClientConfig

    return DevelopmentConfig(
        **baseline.model_dump(include=set(type(baseline).model_fields) - {"project_apps", "openapi_client"}),
        project_apps=project_apps_for(profile, include_inquiry_contacts=include_inquiry_contacts),
        openapi_client=OpenAPIClientConfig(
            enabled=True,
            groups=[OpenAPIGroupConfig(name="crm", title="CRM", apps=["cmdop_crm.crm"])],
        ),
    )
