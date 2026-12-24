"""The lead intake process serves these two paths and nothing else."""
from django.urls import path

from apps.crm.apps.sales import intake_http

urlpatterns = [path("intake/v1/lead", intake_http.lead), path("intake/v1/health", intake_http.health)]
