"""Read-only portal-wide search endpoint (#125)."""
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from accounts import mfa, portal_redirect

from . import search as search_service


def _account_or_redirect(request):
    user = mfa.current_account(request)
    if user is None:
        return None, redirect("accounts:login")
    if mfa.requires_mfa(user) and not mfa.verified_for(request, user):
        # Never persist the search query in the session-backed MFA destination.
        portal_redirect.remember_destination(request, request.path)
        return None, redirect(
            "accounts:mfa_challenge" if mfa.has_device(user) else "accounts:mfa_setup",
        )
    return user, None


@never_cache
@require_safe
def search(request):
    user, response = _account_or_redirect(request)
    if user is None:
        return response
    raw_query = request.GET.get("q", "")
    if request.GET.get("format") == "json":
        result = search_service.search(request, raw_query, autocomplete=True, user=user)
        response = JsonResponse({
            "query": result["query"],
            "min_length": search_service.MIN_QUERY_LENGTH,
            "too_short": result["too_short"],
            "truncated": result["truncated"],
            "results": [hit.as_dict() for hit in result["hits"]],
        })
        response["Cache-Control"] = "no-store, private"
        return response
    result = search_service.search(request, raw_query, user=user)
    return render(request, "website/search.html", {
        "query": result["query"],
        "hits": result["hits"],
        "too_short": result["too_short"],
        "truncated": result["truncated"],
        "min_length": search_service.MIN_QUERY_LENGTH,
        "max_length": search_service.MAX_QUERY_LENGTH,
    })
