"""Framework routes only: no CRM business operations yet."""
from django.contrib import admin
from django.urls import path
from api.health import health
from django_cfg import add_django_cfg_urls, admin_urlpatterns

urlpatterns = [path("integration/health/", health)] + add_django_cfg_urls(admin_urlpatterns(admin.site))
