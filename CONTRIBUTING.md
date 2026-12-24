# Contributing

This repository is written from a private one with each release. A pull request cannot be merged here as it is, so please open an issue first:
what you want to do, and what stands in the way. A small patch in the issue is welcome; we bring it into the next release and name you.

Never put real customer data into an issue, a test or a screenshot.

## Run the checks

```sh
docker compose -f checks/compose.yaml run --build --rm django
docker build -t crm-web projects/solution/frontend -f projects/solution/frontend/apps/web/Dockerfile
docker run --rm --network none crm-web pnpm --filter @reforms-crm/web check
```

They need Docker and nothing else. GitHub runs the same commands ([checks.yaml](.github/workflows/checks.yaml)).
