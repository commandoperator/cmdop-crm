FROM ghcr.io/astral-sh/uv:0.9-python3.12-bookworm-slim
# Debian 12 bookworm-security fixed system TLS floor (DSA-6335-1 and later).
# The uv base carries older libssl3 AND the separate openssl CLI package.
# Upgrade only these already installed Debian packages, fail closed if either
# actual version is below the reviewed Debian12 amd64 security revision.
RUN set -eux; \
    apt-get update; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --only-upgrade libssl3 openssl; \
    for pkg in libssl3 openssl; do \
        found="$(dpkg-query -W -f='${Version}' "$pkg")"; \
        dpkg --compare-versions "$found" ge '3.0.22-1~deb12u2'; \
    done; \
    rm -rf /var/lib/apt/lists/*
ENV UV_PROJECT_ENVIRONMENT=/opt/venv PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/tmp
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY --chown=1000:1000 api api
COPY --chown=1000:1000 modules modules
COPY --chown=1000:1000 apps apps
COPY --chown=1000:1000 consumers consumers
COPY --chown=1000:1000 tests tests
COPY --chown=1000:1000 manage.py manage.py
RUN chown 1000:1000 /app
USER 1000:1000
ENTRYPOINT []
CMD ["/opt/venv/bin/python", "-m", "api.schema_gate", "serve"]
