# {{name}} CRM

A CRM instance on the CRM Core.

| Path | Owner | What |
|---|---|---|
| `core/` | CRM Core (submodule at a `core-vX.Y.Z` tag) | never edited here; a fix goes to the core repository, a new tag, then `make crm-core-update` |
| `django/{{package}}/` | this instance | the consumer Django app (models, words, sections) |
| `django/settings_test.py`, `django/manage.py` | this instance | the composition: core apps + this consumer |
| `django/settings_{web,mail,send}.py`, `django/deploy_facts.py` | this instance | production: the core's settings with this deployment's host, database, roles and apps (`deploy` in `crm-instance.json`) |
| `frontend/packages/deployment-profiles/` | this instance | replaces the core's package of that name: brand, sidebar modules, words |
| `frontend/apps/*`, `frontend/packages/*` | this instance | own UI packages; `pnpm-workspace.yaml` and `package.json` are GENERATED |
| `crm-instance.json` | this instance | names, consumer apps, replaced core packages, production deployment facts (no secrets) |

## Private Web plan

`make crm-core-compose` renders `compose.private.yaml` with Docker Compose.
See the [inputs and image layout](core/projects/instance/README.md#run).
Reserve `crm-instance-{{network_name}}-pgdata-v1` separately. The secret
directory is `CRM_SECRET_ROOT/crm-instance-{{network_name}}`. This step only
renders a plan. It never provisions a database, starts a worker or opens a route.

## Select the Web profile

Set `CRM_WEB_PROFILE={{consumer_id}}` for this instance. Its Django consumer and Web profile
share this ID. The workspace and project lookups must both name it. A missing or different
consumer leaves the workspace closed even if the sign-in itself succeeds. Keep the ID distinct
from the project brand, host and organization grants.

## Update the Core

1. Run `make crm-core-status`. Save pending edits to the pin, generated workspace and lockfile.
2. Use the test interpreter with the candidate's Django dependencies. Set `CRM_INSTANCE_PYTHON` to its absolute path when needed.
3. Run `make crm-core-update CORE_REF=core-vX.Y.Z`. It checks Django and migration drift with `settings_test`, regenerates the workspace and verifies the refreshed lockfile. It does not apply migrations.
4. Run `(cd frontend && pnpm install --frozen-lockfile)` and check this instance's packages.
5. Review and commit `core`, `frontend/pnpm-workspace.yaml`, `frontend/package.json` and `frontend/pnpm-lock.yaml` together. Then run `make crm-core-check` against the committed pin.

If the update fails, check `git status` after the automatic rollback. The [kit guide](core/projects/instance/README.md) explains each check.
