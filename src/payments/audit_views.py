"""Separate read-only Kassenprüfung view (#127-core)."""
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from cashbook import access as cashbook_access

from . import access, audit


@never_cache
@require_safe
def overview(request):
    granted = access.require(request)
    year, error = audit.parse_year(request.GET.get("jahr"))
    data = audit.build(year) if not error else {
        "year": year, "today": None,
        "cash": {
            "report": None, "error": error, "totals": None,
            "accounts": [], "events": [], "reconciliations": [],
            "events_truncated": False, "reconciliations_truncated": False,
        },
        "ledger": {
            "unknown": True, "error": error, "open": None, "credit": None,
            "open_label": "unbekannt", "credit_label": "unbekannt",
            "as_of": None, "as_of_label": "", "period_label": "",
        },
        "association": {
            "campaign": None, "rows": [], "error": error, "unknown": True,
        },
        "liability_open_label": "unbekannt",
        "liability_overpaid_label": "unbekannt", "audits": None,
        "audits_error": error,
    }
    data.update({
        "error": error,
        "can_export": cashbook_access.can_export(request),
        "can_manage": access.MANAGE in granted,
    })
    return render(request, "payments/audit.html", data, status=400 if error else 200)
