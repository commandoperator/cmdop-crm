# Django

The records, the rights and the commands of the CRM, on [django-cfg](https://djangocfg.com).

| Folder | Holds |
|---|---|
| `api` | settings for each process (Web, mail, send, lead intake), URLs, the check for missing migrations at the start |
| `cmdop_crm/access` | organizations, projects, memberships, grants and API keys |
| `cmdop_crm/crm` | [people, mail, sales, the assistant](cmdop_crm/crm/README.md) |
| `cmdop_crm/communications` | mailboxes, sending and its workers |
| `cmdop_crm/calls` | video calls; off by default |
| `consumers` | the Django app of one business. `saas` is an example |

A production process takes its host, database and roles from `api/settings/own_deployment.py`, or from `api.settings.deploy.use()` in a
deployment of your own ([the kit](../../instance/README.md)). Secrets are files, never environment values in the image.

The tests need PostgreSQL 17: they check row locks and grants. `cmdop_crm/access/tests` is a good place to see how a right is decided.
