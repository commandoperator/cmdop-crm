"""The two paths of the assistant's worker, on a private bridge only. Never routed by the Web gateway.

    POST /internal/assistant/next/                 200 {"run": {...}} · 204 nothing waits
    POST /internal/assistant/runs/<id>/events/     200 {"go_on": true|false}     body {"number": n, "events": [{"kind", "data"}, ...]}
                                                   and "model" once the provider has named it

`Authorization: Bearer <worker key>`. The third path, `/internal/assistant/mcp/`, takes the key of one run instead.
"""
import hmac
import json

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.urls import path
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .mcp import KEY_PREFIX, mcp_view
from .queue import report, take_next

LIMIT = 1024 * 1024


def _worker(request):
    key = getattr(settings, "CRM_ASSISTANT_WORKER_KEY", "") or ""
    given = request.headers.get("Authorization", "")
    return len(key) >= 32 and hmac.compare_digest(given.encode("utf-8", "replace"), f"Bearer {key}".encode())


def _refused():
    return JsonResponse({"detail": "Unauthorized."}, status=401)


@transaction.non_atomic_requests
@csrf_exempt  # no cookie and no browser: the key is the proof
@require_POST
def next_run(request):
    if not _worker(request):
        return _refused()
    run = take_next()
    return JsonResponse({"run": run}) if run else HttpResponse(status=204)


@transaction.non_atomic_requests
@csrf_exempt
@require_POST
def run_events(request, run_id):
    if not _worker(request):
        return _refused()
    length = request.headers.get("Content-Length", "")
    if not length.isdigit() or int(length) > LIMIT:
        return JsonResponse({"detail": "Too long."}, status=413)
    try:
        body = json.loads(request.body)
        if not isinstance(body, dict) or set(body) not in ({"number", "events"}, {"number", "events", "model"}):
            raise ValueError("Unknown body.")
        return JsonResponse({"go_on": report(run_id, body["number"], body["events"], body.get("model", ""))})
    except (ValueError, TypeError, KeyError, RecursionError):
        return JsonResponse({"detail": "Unknown report."}, status=400)


@csrf_exempt
def run_tools(request):
    """The tools for the run in progress. A person's own API key has no use here."""
    if request.headers.get("Authorization", "").startswith("Bearer " + KEY_PREFIX):
        return _refused()
    return mcp_view(request)


urlpatterns = [
    path("internal/assistant/next/", next_run),
    path("internal/assistant/runs/<uuid:run_id>/events/", run_events),
    path("internal/assistant/mcp/", run_tools),
]
