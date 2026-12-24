"""Network-free test composition of this instance: the core's test baseline plus the instance's consumer apps."""
import json
import os
from pathlib import Path

from django_cfg import set_current_config

if os.environ.get("CRM_STAGE", "test") != "test":
    raise RuntimeError("the instance test composition requires CRM_STAGE=test")

from api.settings.test import *  # noqa: E402,F401,F403
from consumers.registry import instance_test_config  # noqa: E402

_manifest = json.loads((Path(__file__).resolve().parent.parent / "crm-instance.json").read_text())
config = instance_test_config(_manifest["consumer_apps"])
set_current_config(config)
INSTALLED_APPS = config.get_all_settings()["INSTALLED_APPS"]
