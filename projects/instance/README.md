# A deployment of your own

A deployment is a small repository of your business with this one inside it as a submodule named `core`, at a release tag. Your names, pages
and Django app live beside it, so an update of the core is one changed line and never a merge.

It needs a release tag `core-vX.Y.Z` of this repository. There is none before the first release.

## Create it

```sh
git submodule add https://github.com/commandoperator/cmdop-crm core
git -C core checkout core-vX.Y.Z
python3 -I -B core/projects/instance/crm_core.py init --name sample_team --package sample_crm --scope @sample-crm --label crm_sample
(cd frontend && pnpm install)
```

`crm-instance.json` now names the host `crm.sample-team.invalid`. Put the real one there and in `frontend/packages/deployment-profiles`. Commit,
then run `make crm-core-check`: it compares the submodule, the generated files and both places that name the host.

## Build

```sh
python3 -I -B core/projects/instance/prepare_images.py --instance "$PWD" --output /path/to/new/folder
```

It writes two build contexts, `django` and `web`, from committed files only, with a list of their hashes.

## Create or update the database

`make crm-core-provision-plan` prints a Compose plan with a one-off service, `provision`. Run it before the first start and before each release.
[provision.py](provision.py) creates the owner and the Web role, applies the migrations and gives the Web role exactly the
[rights it needs](../docker/web-production/runtime-role.sql). It stops when the role could change the schema or somebody's access.

Sign-in is closed. Only existing accounts and the people whose SHA-256 of a trimmed, lower-case address is in `CRM_INVITED_SHA256` or
`CRM_WORKSPACE_OWNER_SHA256` get a code. A named owner gets a workspace at the next `provision` after the first sign-in.

A second factor is required: at the first sign-in a person scans a QR code with an authenticator app.

## Run

`make crm-core-compose` prints the plan for a private start and `make crm-core-public-plan` the one behind a reverse proxy. Both only print.
Before the first plan:

1. `docker volume create crm-instance-sample-team-pgdata-v1`: the database lives in a volume that no plan removes.
2. A folder `crm-instance-sample-team` with one file for each secret: `bootstrap_password`, `owner_password`, `db_password`, `django_secret`,
   `smtp_username`, `smtp_password`, `visitor_secret`. Long random values, except the two from your mail provider.
3. In the environment: `CRM_PG_IMAGE`, `CRM_CACHE_IMAGE`, `CRM_DJANGO_IMAGE` and `CRM_WEB_IMAGE` as full `sha256:` ids, `CRM_WEB_OPERATOR_PORT`,
   `CRM_SECRET_ROOT` (the parent of that folder), `CRM_SMTP_HOST`, `CRM_EMAIL_FROM`, and `CRM_WEB_PROFILE=sample-team`.

Then: save the provision plan to a file, start `postgres` from it, run `provision` once, and start the private plan.

## Switches in `crm-instance.json`

`"organizations": {"Team A": ["North", "South"]}`, beside `deploy`, gives the one owner an organization with several projects. Without it there is one project.

| `deploy` | Meaning |
|---|---|
| `"sales": true` | leads and the pipeline; read only without the three below |
| `"lead_marks": true` | a person may mark a lead answered, not a fit or spam |
| `"lead_convert": true` | a person may turn a lead into a contact and a deal, and take that back. Needs `lead_marks` |
| `"deal_moves": true` | a person may move or close a deal, take a move back and set its next day. Needs `lead_convert` |
| `"second_factor": false` | no authenticator app. Not for real client data |

## Work with the data

- `manage.py import_records --tenant T --project P --file rows.jsonl` brings in people and old leads. Without `--apply` it rolls back. A person who
  asked not to be written to keeps that mark (`"do_not_contact": true`).
- `manage.py erase_person --tenant T --project P --contact ID` empties everything about one person. With `--apply` there is no undo. It does not
  reach the mailbox, the names and first words in All mail, or old backups, so keep a list of the ids and run it again after a restore.
- `backup.sh INSTANCE OUT_DIR` dumps the database, restores the dump in a disposable PostgreSQL and keeps it only when both are equal.

These commands need the schema owner: [owner_command.py](owner_command.py) runs them, because the Web role may not.

## Update

`make crm-core-status` shows the newest release. `make crm-core-update CORE_REF=core-vX.Y.Z` moves the submodule, runs Django's checks and refreshes
the lockfile, or puts everything back. It applies no migration: `provision` does.
