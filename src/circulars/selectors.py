"""Bounded read projections and delivery aggregates for circulars (#48)."""
from django.db.models import Case, CharField, Count, Exists, F, OuterRef, Q, Value, When
from django.db.models.functions import Coalesce

from .models import EXCLUSION_LABEL_MAP, Circular, CircularRecipient

ISSUE_STATES = ("dead", "uncertain", "cancelled", "expired")
STATE_LABELS = {
    "pending": "Wartend",
    "sending": "In Bearbeitung",
    "sent": "Angenommen (keine Zustellgarantie)",
    "dead": "Fehlgeschlagen",
    "uncertain": "Unklar",
    "cancelled": "Nicht zugestellt",
    "expired": "Abgelaufen",
    "skipped": "Übersprungen",
}
STATE_TONES = {
    "pending": ("neutral", "clock"),
    "sending": ("info", "send"),
    "sent": ("success", "check-circle"),
    "dead": ("error", "alert-circle"),
    "uncertain": ("warning", "alert-circle"),
    "cancelled": ("warning", "ban"),
    "expired": ("neutral", "clock"),
    "skipped": ("warning", "user-x"),
}
ERROR_LABELS = {
    **EXCLUSION_LABEL_MAP,
    "connect": "Verbindungsfehler vor Übergabe",
    "send_unknown": "Sendung unklar",
    "lease_expired": "Unterbrochener Versand unklar",
    "restore_review": "Nach Wiederherstellung gesperrt",
    "circular_unavailable": "Empfänger nicht mehr zustellbar",
    "invalid_payload": "Ungültiger Auftrag",
    "invalid_snapshot": "Ungültiger Snapshot",
    "materialization_error": "Materialisierung fehlgeschlagen",
    "role_unavailable": "Rolle nicht mehr aktiv oder zugeordnet",
    "expired": "Abgelaufen",
    "unknown_job": "Auftrag unklar",
}


def _state_expression():
    return Case(
        When(skipped_reason__gt="", then=Value("skipped")),
        When(mail_event__isnull=False, then=F("mail_event__state")),
        When(mail_state__gt="", then=F("mail_state")),
        When(queued_at__isnull=False, then=Value("uncertain")),
        default=Value("pending"),
        output_field=CharField(max_length=16),
    )


def _error_expression():
    return Case(
        When(skipped_reason__gt="", then=F("skipped_reason")),
        When(mail_event__isnull=False, then=Coalesce(F("mail_event__error_code"), Value(""))),
        When(mail_state__gt="", then=F("mail_error")),
        When(queued_at__isnull=False, then=Value("unknown_job")),
        default=Value(""),
        output_field=CharField(max_length=32),
    )


def delivery_summaries(dispatch_ids):
    ids = list(dict.fromkeys(dispatch_ids))
    if not ids:
        return {}
    queryset = CircularRecipient.objects.filter(dispatch_id__in=ids).annotate(
        _state=_state_expression(), _error=_error_expression(),
    )
    result = {
        dispatch_id: {"counts": {}, "errors": [], "total": 0} for dispatch_id in ids
    }
    for row in queryset.values("dispatch_id", "_state").annotate(total=Count("pk")):
        entry = result.get(row["dispatch_id"])
        if entry is not None:
            entry["counts"][row["_state"]] = row["total"]
            entry["total"] += row["total"]
    error_rows = queryset.exclude(_error="").values("dispatch_id", "_error").annotate(
        total=Count("pk"),
    )
    errors = {}
    for row in error_rows:
        errors.setdefault(row["dispatch_id"], []).append((row["_error"], row["total"]))
    for dispatch_id, rows in errors.items():
        result[dispatch_id]["errors"] = [
            {"code": code, "label": ERROR_LABELS.get(code, code), "count": count}
            for code, count in sorted(rows, key=lambda item: (-item[1], item[0]))
        ]
    return result


def state_rows(summary):
    counts = summary.get("counts", {}) if summary else {}
    if not counts and summary and summary.get("total"):
        counts = {"pending": summary["total"]}
    rows = []
    for state, label in STATE_LABELS.items():
        count = counts.get(state, 0)
        if not count:
            continue
        tone, icon = STATE_TONES[state]
        rows.append({
            "state": state, "label": label, "count": count, "tone": tone, "icon": icon,
        })
    return rows


def overall_status(summary):
    if not summary or not summary.get("total"):
        return {"key": "sending", "label": "In Versand", "icon": "send", "tone": "info"}
    counts = summary["counts"]
    total = summary["total"]
    if counts.get("pending", 0) + counts.get("sending", 0):
        return {"key": "sending", "label": "In Versand", "icon": "send", "tone": "info"}
    if any(counts.get(state, 0) for state in ISSUE_STATES + ("skipped",)):
        return {"key": "issues", "label": "Mit Versandproblemen", "icon": "alert-circle", "tone": "warning"}
    if counts.get("sent", 0) == total:
        return {"key": "sent", "label": "Versendet (angenommen)", "icon": "check-circle", "tone": "success"}
    return {"key": "issues", "label": "Mit Versandproblemen", "icon": "alert-circle", "tone": "warning"}


def admin_circulars(search="", status=""):
    queryset = Circular.objects.only(
        "id", "subject", "revision", "recipient_mode", "updated_at", "created_at",
        "created_by_id",
    )
    if search:
        queryset = queryset.filter(Q(subject__icontains=search) | Q(body__icontains=search))
    if status == "draft":
        queryset = queryset.filter(dispatch__isnull=True)
    elif status == "confirmed":
        queryset = queryset.filter(dispatch__isnull=False)
    elif status == "issues":
        issue = (
            Q(skipped_reason__gt="")
            | Q(mail_event__state__in=ISSUE_STATES)
            | (Q(mail_event__isnull=True) & Q(mail_state__in=ISSUE_STATES))
            | (Q(mail_event__isnull=True, mail_state="", queued_at__isnull=False))
        )
        recipient_issue = Exists(CircularRecipient.objects.filter(
            dispatch__circular_id=OuterRef("pk"),
        ).filter(issue))
        queryset = queryset.filter(dispatch__isnull=False).filter(
            recipient_issue | Q(dispatch__validation_error__gt=""),
        )
    return queryset.order_by("-updated_at", "-created_at", "pk")
