# Official Node.js 2026-12-09 HIGH security release; immutable multi-arch manifest.
# The CRM-owned consumer copies only patched Node from this registry stage.
# crm-toolbox:dev is a separate, locally built parent and MUST NOT be pulled.
ARG PATCHED_NODE_IMAGE=node:22.24.0-bookworm-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070
FROM ${PATCHED_NODE_IMAGE} AS node_security_runtime

FROM crm-toolbox:dev
COPY --from=node_security_runtime /usr/local/bin/node /usr/local/bin/node
RUN test "$(node --version)" = "v22.24.0"
USER root
WORKDIR /workspace/frontend
COPY --chown=1000:1000 package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY --chown=1000:1000 apps/storybook/package.json apps/storybook/package.json
COPY --chown=1000:1000 apps/web/package.json apps/web/package.json
COPY --chown=1000:1000 packages packages
COPY --chown=1000:1000 apps/meet apps/meet
RUN chown 1000:1000 /workspace/frontend
USER 1000:1000
ENV HOME=/tmp NEXT_TELEMETRY_DISABLED=1 CI=true
RUN pnpm --filter @reforms-crm/meet... install --frozen-lockfile
RUN pnpm --filter @reforms-crm/meet check
RUN pnpm --filter @reforms-crm/meet build
ENV NODE_ENV=production
ENTRYPOINT []
CMD ["pnpm", "--filter", "@reforms-crm/meet", "start"]
