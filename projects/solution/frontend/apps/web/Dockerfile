# The Web of the deployment in packages/deployment-profiles. Build context: projects/solution/frontend.
FROM node:22-bookworm-slim
RUN npm install --global pnpm@12.18.0
USER root
WORKDIR /workspace/frontend
RUN chown 1000:1000 /workspace/frontend
COPY --chown=1000:1000 . .
USER 1000:1000
ENV HOME=/tmp NEXT_TELEMETRY_DISABLED=1 CI=true
RUN pnpm --filter @reforms-crm/web... install --frozen-lockfile
RUN pnpm --filter @reforms-crm/web build
ENV NODE_ENV=production
CMD ["pnpm", "--filter", "@reforms-crm/web", "start"]
