"""Access authority for the project assistant.

`assistant_use` is its own project grant and requires directory read: the assistant answers about the project's
records, so a person who cannot read them cannot ask. It is provisioned with the whole directory grant
(`set_directory_access`), so withdrawing read withdraws it too. Every command and every log read checks it again.
"""
from .directory import _lock_directory_actor, directory_grants


def assistant_grants(*, actor_id, tenant_id, project_id):
    """Current account, directory read and assistant admission for one project."""
    return directory_grants(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id).filter(assistant_use=True)


def lock_assistant_user(*, actor_id, tenant_id, project_id):
    """Same lock order as every directory writer; requires the project's assistant grant."""
    _lock_directory_actor(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id, action="assistant_use")
