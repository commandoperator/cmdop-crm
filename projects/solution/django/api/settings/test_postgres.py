"""The test settings on a throwaway PostgreSQL: row locks, grants and constraints do not exist in SQLite. See checks/compose.yaml."""
import os

from django_cfg import set_current_config

from api.settings.test import *  # noqa: F401,F403
from consumers.registry import development_config

config = development_config(os.environ.get("CRM_DEV_PROFILE", "core"), include_inquiry_contacts=True)
set_current_config(config)
INSTALLED_APPS = config.get_all_settings()["INSTALLED_APPS"]
DATABASES = {"default": {"ENGINE": "django.db.backends.postgresql", "NAME": "crm", "USER": "crm", "HOST": "postgres", "PORT": "5432", "CONN_MAX_AGE": 0}}
