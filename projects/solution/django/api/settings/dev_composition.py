"""Process-local developer composition over the shared, network-free test settings."""
import os

from django_cfg import set_current_config

if os.environ.get("CRM_STAGE", "test") != "test":
    raise RuntimeError("CRM developer composition requires test settings")

from api.settings.test import *  # noqa: E402,F401,F403
from consumers.registry import development_config

config = development_config(os.environ.get("CRM_DEV_PROFILE"))
set_current_config(config)
INSTALLED_APPS = config.get_all_settings()["INSTALLED_APPS"]
