"""Fixed synthetic integration readiness probe; no sensitive diagnostics."""
import os

from django.db import connection
from django.http import JsonResponse
from django.views.decorators.http import require_safe


@require_safe
def health(request):
    ok = False
    try:
        from redis import Redis
        if os.environ.get("CRM_STAGE") == "integration":
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                db_ok = cursor.fetchone() == (1,)
            with Redis.from_url(os.environ["CRM_REDIS_URL"], socket_timeout=2, socket_connect_timeout=2) as cache:
                ok = db_ok and cache.ping() is True
    except Exception:
        # Only report readiness, never connection strings or exception details.
        pass
    response = JsonResponse({"ok": ok}, status=200 if ok else 503)
    response["Cache-Control"] = "no-store"
    return response
