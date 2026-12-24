"""Generated settings from the released Django-CFG configuration."""
from api.settings.config import config

locals().update(config.get_all_settings())
