from django.db import DatabaseError, connection
from django.http import JsonResponse
from django.views.decorators.http import require_safe


@require_safe
def health(request):
    """Liveness only: do not query or expose database or configuration details."""
    return JsonResponse({"status": "ok"})


@require_safe
def ready(request):
    """Minimal connectivity check; deployment separately verifies schema migrations."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ok"})
