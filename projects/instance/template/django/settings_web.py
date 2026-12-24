"""Production web process of this instance: the core's production_web with this instance's deployment."""
import deploy_facts  # noqa: F401  (chooses the deployment first)
from api.settings.production_web import *  # noqa: E402,F401,F403
