"""Typed API client generation for the CRM Web application.

Run from the Django solution with ``python manage.py gen --groups crm``.
The ``crm`` OpenAPI group is registered by the CRM umbrella; generated source
is retained under ``openapi/clients`` and copied to the one Web consumer path.
"""
from pathlib import Path

from django_cfg.modules.django_generator import Config, Language, OpenAPI, Target, TargetType

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT.parent / "frontend"
SOURCE_ROOT = ROOT / "openapi" / "clients"
WEB_API = FRONTEND / "apps" / "web" / "app" / "_lib" / "api" / "generated"

config = Config(
    openapi=OpenAPI(
        source_root=SOURCE_ROOT,
        targets=[
            Target(
                lang=Language.TYPESCRIPT,
                type=TargetType.WEB,
                path=WEB_API,
                groups=["crm"],
            ),
        ],
    ),
)


if __name__ == "__main__":
    import os
    import sys

    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "api.settings.dev_composition")
    os.environ.setdefault("CRM_STAGE", "test")
    os.environ.setdefault("CRM_DEV_PROFILE", "core")

    import django

    django.setup()

    from django_cfg.modules.django_generator import run

    logger = run(config)
    sys.exit(1 if logger.stats.errors else 0)
