# CMDOP CRM

A small CRM for a team that sells by mail and web forms. People, companies, inquiries and deals in one place, on your own server.
Django and PostgreSQL behind, Next.js in front.

**Status: early.** Its authors use it, and its interfaces still change between releases.

## Try it

You need Docker with Compose, about 4 GB of free disk and port 443 free on your machine.

```sh
docker compose up --build
```

The first build takes several minutes. When the log says `ready`, open <https://crm.localhost>. The browser warns once, because the
certificate is made on your machine. Sign in as `owner@example.com`. No mail is sent: the code is in the log.

```sh
docker compose logs django | grep -i code
```

The people and inquiries are invented. `docker compose down --volumes` removes everything.

## What works in the demo

- Inquiries: read one, see how the person wants to be answered, mark it as answered, not now or spam.
- People and companies.
- The pipeline page, empty until you configure stages.

The mail inbox needs a mailbox connected through Nylas. The demo has none.

## Use it for a business

Do not put the demo on the internet: it prints sign-in codes. [projects/instance](projects/instance/README.md) lays out a deployment of
your own, with this repository as a pinned submodule, your names and pages beside it, and separate database roles.

## How it is built

| Folder | Holds |
|---|---|
| `projects/solution/django` | the records, the rights, the commands. Every write checks who asks |
| `projects/solution/frontend` | the pages. They reach Django only through a closed list of requests |
| `projects/instance` | the kit for a deployment |
| `projects/assistant` | an optional assistant that reads and proposes and never changes a record. Building its image downloads the engine, Claude Code, from npm; that program has its own licence |

The npm packages are called `@reforms-crm/*`, after the CRM's first name; nothing is published under it.

This repository is written from a private one with each release, so its history is short and a change goes through [an issue](CONTRIBUTING.md) first.

[MIT](LICENSE). The framework is [django-cfg](https://djangocfg.com).
