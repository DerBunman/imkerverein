from django.http import JsonResponse
from django.views.decorators.http import require_safe


@require_safe
def health(request):
    """Liveness only: do not query or expose database or configuration details."""
    return JsonResponse({"status": "ok"})
