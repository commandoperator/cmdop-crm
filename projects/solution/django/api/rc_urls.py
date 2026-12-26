"""Private framework routes and the workspace reads."""
from django.contrib import admin
from django_cfg import add_django_cfg_urls, admin_urlpatterns

from cmdop_crm import routes

urlpatterns = [*routes.workspace(), *add_django_cfg_urls(admin_urlpatterns(admin.site))]
