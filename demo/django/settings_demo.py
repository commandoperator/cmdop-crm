"""The production settings for a try on one machine: a mail is printed to the log, and its code is enough to sign in."""
from dataclasses import replace

from api.settings.deploy import use
from api.settings.own_deployment import OWN

use(replace(OWN, second_factor=False))

from api.settings.production_web import *  # noqa: E402,F401,F403

MAILERS = {"default": {"BACKEND": "django.core.mail.backends.console.EmailBackend"}}
