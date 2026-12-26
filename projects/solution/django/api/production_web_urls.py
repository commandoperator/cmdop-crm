"""The production Web process: PostgreSQL readiness, the CRM's own routes and django-cfg's sign-in."""
from django.contrib import admin
from django.db import connection
from django.http import JsonResponse
from django.urls import path
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from django_cfg import add_django_cfg_urls, admin_urlpatterns

from api.settings.deploy import current
from cmdop_crm import routes


@require_GET
@never_cache
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        return JsonResponse({"ok": cursor.fetchone() == (1,)})


_deploy = current()
urlpatterns = [
    path("internal/web-health/", health),
    *routes.web(lead_marks=_deploy.lead_marks, lead_convert=_deploy.lead_convert, deal_moves=_deploy.deal_moves),
    *add_django_cfg_urls(admin_urlpatterns(admin.site)),
]
