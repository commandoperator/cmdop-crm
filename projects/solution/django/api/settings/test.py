"""No external services in the test profile; migrations remain enabled."""
import os
import secrets

os.environ.setdefault("CRM_STAGE", "test")
if os.environ["CRM_STAGE"] != "test":
    raise RuntimeError("Tests must not use the integration database")
os.environ.setdefault("CRM_SECRET_KEY", secrets.token_urlsafe(64))

from api.settings.base import *  # noqa: E402,F401,F403

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
