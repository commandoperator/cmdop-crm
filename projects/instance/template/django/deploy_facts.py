"""This instance's production deployment, from crm-instance.json. Import it before a core production module."""
import json
from pathlib import Path

from api.settings.deploy import Deploy, use

_manifest = json.loads((Path(__file__).resolve().parent.parent / "crm-instance.json").read_text())
use(Deploy(**_manifest["deploy"], consumer_apps=tuple(_manifest["consumer_apps"])))
