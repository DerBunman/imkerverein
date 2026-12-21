"""Bounded read projections and portal-task projection for the annual plan."""
from collections import defaultdict
from datetime import date

from django.db.models import Prefetch, Q, prefetch_related_objects
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import PermissionCode
from accounts.request_cache import read_cached

from . import access
from .models import AnnualCycleStep, AnnualCycleVersion, Process

EXCLUDED_FROM_TASKS = frozenset({Process.COLONY_REPORT, Process.FEE_TARIFF_ASSESSMENT})
MAX_TASK_ACCOUNTS = 100
AUDIT_ACTION_LABELS = {
    "create": "Angelegt",
    "update": "Geändert",
    "activate": "Aktiviert",
    "supersede": "Abgelöst",
}


def _completion_statuses(years):
    """Bundle indicator queries for all visible plan years (no per-plan SQL growth)."""
    years = sorted(set(years))
    if not years:
        return {}
    from cashbook.models import CashAccount, CashPeriodEvent
    from fees.models import AssociationEvidence, AssociationReport, FeeSchedule
    from members.models import ColonyReportingYear

    campaigns = set(
        ColonyReportingYear.objects.filter(pk__in=years).values_list("pk", flat=True),
    )
    schedules = {}
    for year, version in FeeSchedule.objects.filter(
        year__in=years, approved_at__isnull=False,
    ).order_by("year", "-version").values_list("year", "version")[:MAX_TASK_ACCOUNTS]:
        schedules.setdefault(year, version)
    kinds = defaultdict(set)
    for campaign_id, kind in AssociationEvidence.objects.filter(
        campaign_id__in=years,
    ).values_list("campaign_id", "kind").distinct()[:MAX_TASK_ACCOUNTS * 2]:
        kinds[campaign_id].add(kind)
    report_years = set(
        AssociationReport.objects.filter(
            campaign_id__in=years, kind__in=["full", "partial"],
        ).values_list("campaign_id", flat=True).distinct()[:MAX_TASK_ACCOUNTS],
    )
    max_cutoff = date(max(years), 12, 31)
    all_accounts = list(
        CashAccount.objects.filter(opening_on__lte=max_cutoff).order_by("opening_on", "pk")[
            :MAX_TASK_ACCOUNTS + 1
        ],
    )
    account_ids = [account.pk for account in all_accounts[:MAX_TASK_ACCOUNTS]]
    period_events = {}
    if account_ids:
        events = CashPeriodEvent.objects.filter(
            account_id__in=account_ids, year__in=years,
        ).order_by("account_id", "year", "-pk").distinct("account_id", "year")
        for event in events:
            period_events[(event.account_id, event.year)] = event
    result = {}
    for year in years:
        cutoff = date(year, 12, 31)
        accounts = [account for account in all_accounts if account.opening_on <= cutoff]
        accounts_overflow = len(accounts) > MAX_TASK_ACCOUNTS
        accounts = accounts[:MAX_TASK_ACCOUNTS]
        ids = [account.pk for account in accounts]
        closed_count = sum(
            1 for account_id in ids
            if (event := period_events.get((account_id, year))) and event.kind == "close"
        )
        cash_complete = bool(ids) and not accounts_overflow and closed_count == len(ids)
        has_report = year in campaigns and (
            "report" in kinds[year] or year in report_years
        )
        has_remittance = "remittance" in kinds[year]
        association_complete = has_report and has_remittance
        result[year] = {
            Process.COLONY_REPORT: {
                "completed": False,
                "state_label": ("Meldejahr eingerichtet (Indikator)"
                                if year in campaigns else "Meldejahr nicht eingerichtet (Indikator)"),
                "hint": "Nur Indikator; die bestehende Völkermeldung bleibt eigener Vorgang.",
                "url": reverse("member_admin:colony_index") + f"?jahr={year}",
            },
            Process.FEE_TARIFF_ASSESSMENT: {
                "completed": False,
                "state_label": ("Jahrestarif freigegeben (Indikator)" if year in schedules
                                else "Kein freigegebener Jahrestarif (Indikator)"),
                "hint": "Nur Indikator; Tarifentwurf und Freigabe bleiben eigener Vorgang.",
                "url": reverse("fees:index"),
            },
            Process.ASSOCIATION_REPORT_REMITTANCE: {
                "completed": False,
                "state_label": ("Meldung und Abführung dokumentiert (Indikator)"
                                if association_complete
                                else "Meldung/Abführung noch nicht vollständig dokumentiert"),
                "hint": ("Nur Dokumentationsindikator; offene Salden und fachliche Erledigung "
                         "bleiben getrennt zu prüfen."
                         if association_complete else
                         f"Meldung: {'vorhanden' if has_report else 'fehlt'}, "
                         f"Abführung: {'vorhanden' if has_remittance else 'fehlt'}."),
                "url": reverse("payments:association") + f"?jahr={year}",
            },
            Process.CASH_CLOSE_AUDIT: {
                "completed": False,
                "state_label": ("Alle Kassenkonten abgeschlossen (Indikator)" if cash_complete
                                else "Kassenabschluss offen" if not accounts_overflow
                                else "Kassenstatus unbekannt"),
                "hint": (f"{closed_count} von {len(ids)} Konten abgeschlossen; Prüfung bleibt eigener Vorgang."
                         if not accounts_overflow else "Mehr als 100 Kassenkonten; Status unvollständig."),
                "url": reverse("cashbook:annual_report") + f"?jahr={year}",
            },
            Process.ANNUAL_REPORT_MEETING: {
                "completed": False,
                "state_label": "Kein gespeicherter Abschlussindikator",
                "hint": "Nicht aus dem Kassenabschluss abgeleitet; Einladung, Bericht und "
                        "Beschlussfassung bleiben eigener Vorgang.",
                "url": reverse("cashbook:annual_report") + f"?jahr={year}",
            },
        }
    return result


def _completion_status(year):
    return _completion_statuses({year}).get(year, {})


def _responsible_label(step):
    parts = []
    if step.responsible_role_id and step.responsible_role:
        parts.append(step.responsible_role.name)
    if step.responsible_code:
        try:
            parts.append(PermissionCode(step.responsible_code).label)
        except ValueError:
            parts.append(step.responsible_code)
    return " / ".join(parts) if parts else "Nicht zugeordnet"


def _step_filter(roles, codes):
    query = Q(responsible_role_id__in=roles or ())
    if codes:
        query |= Q(responsible_code__in=codes)
    return query


def scoped_steps(version, roles, codes):
    return list(
        version.steps.select_related("responsible_role").prefetch_related("reminder")
        .filter(_step_filter(roles, codes)).order_by("process")
    )


def step_rows(version, *, today=None, include_existing=True, steps=None, status=None):
    today = today or timezone.localdate()
    if include_existing and status is None:
        status = _completion_statuses({version.year}).get(version.year, {})
    status = status or {}
    if steps is None:
        steps = list(
            version.steps.select_related("responsible_role").prefetch_related("reminder")
            .order_by("process"),
        )
    rows = []
    for step in steps:
        info = status.get(step.process, {}) if include_existing else {}
        reminder = getattr(step, "reminder", None)
        action_date = (reminder.remind_on if reminder is not None
                       else step.reminder_on or step.due_on)
        overdue = step.due_on < today
        due_now = today >= action_date
        if overdue:
            tone, state = "error", "Überfällig"
        elif due_now:
            tone, state = "warning", "Frist erreicht"
        else:
            tone, state = "neutral", "Geplant"
        rows.append({
            "step": step, "process": step.process, "label": step.get_process_display(),
            "title": step.title, "notes": step.notes, "opens_on": step.opens_on,
            "due_on": step.due_on, "reminder_on": reminder.remind_on if reminder else step.reminder_on,
            "reminder_saved": reminder is not None,
            "responsible": _responsible_label(step),
            "existing_state": info.get("state_label", ""),
            "existing_hint": info.get("hint", ""),
            "existing_url": info.get("url", ""),
            "completed": False, "overdue": overdue, "due_now": due_now,
            "tone": tone, "state_label": state,
            "task_eligible": step.process not in EXCLUDED_FROM_TASKS and due_now,
        })
    return rows


def selected_version(year, version_id=None):
    queryset = AnnualCycleVersion.objects.filter(year=year)
    if version_id is not None:
        chosen = queryset.filter(pk=version_id).first()
        if chosen is not None:
            return chosen
    active = queryset.filter(state=AnnualCycleVersion.State.ACTIVE).first()
    return active or queryset.order_by("-version").first()


def _version_responsibility(roles, codes):
    query = Q(steps__responsible_role_id__in=roles or ())
    if codes:
        query |= Q(steps__responsible_code__in=codes)
    return query


def accessible_version(year, roles, codes):
    """Latest active (else latest) version of the year with a responsible step."""
    queryset = AnnualCycleVersion.objects.filter(year=year).filter(
        _version_responsibility(roles, codes),
    ).distinct()
    active = queryset.filter(state=AnnualCycleVersion.State.ACTIVE).order_by("-version").first()
    return active or queryset.order_by("-version").first()


def default_selection(roles, codes):
    """Accessible default year/version for a responsible non-finance account."""
    active = AnnualCycleVersion.objects.filter(
        state=AnnualCycleVersion.State.ACTIVE,
    ).filter(_version_responsibility(roles, codes)).distinct().order_by(
        "-year", "-version",
    ).values_list("year", "pk").first()
    if active is not None:
        return active
    fallback = AnnualCycleVersion.objects.filter(
        _version_responsibility(roles, codes),
    ).distinct().order_by("-year", "-version").values_list("year", "pk").first()
    return fallback if fallback is not None else (None, None)


def can_view_year(request, year, *, finance=None, version_id=None):
    if finance is None:
        finance = bool(access.finance_permissions(request))
    if finance:
        return True
    roles, codes = access.responsible_identity(request)
    if not roles and not codes:
        return False
    version = selected_version(year, version_id)
    if version is None:
        return False
    return version.steps.filter(_step_filter(roles, codes)).exists()


def _portal_projection(request, *, finance=None):
    if not request.user.is_authenticated:
        return {"visible": False, "count": 0, "year": None, "version": None}
    if finance is None:
        finance = bool(access.finance_permissions(request))
    today = timezone.localdate()
    versions = list(
        AnnualCycleVersion.objects.filter(
            state=AnnualCycleVersion.State.ACTIVE,
            year__gte=today.year - 1, year__lte=today.year + 1,
        ).order_by("year")[:10]
    )
    if not versions:
        return {"visible": bool(finance), "count": 0, "year": None, "version": None}
    roles, codes = access.responsible_identity(request)
    if not roles and not codes:
        return {"visible": bool(finance), "count": 0, "year": None, "version": None}
    responsibility = _step_filter(roles, codes)
    prefetch_related_objects(versions, Prefetch(
        "steps",
        queryset=AnnualCycleStep.objects.filter(responsibility)
        .select_related("responsible_role", "reminder").order_by("process"),
    ))
    visible = bool(finance)
    count = 0
    target_year = target_version = None
    for version in versions:
        steps = list(version.steps.all())
        rows = step_rows(
            version, today=today, include_existing=False, steps=steps,
        )
        for row in rows:
            step = row["step"]
            responsible = (
                (step.responsible_role_id and step.responsible_role_id in roles)
                or (step.responsible_code and step.responsible_code in codes)
            )
            if responsible:
                visible = True
                if row["task_eligible"] and step.process not in EXCLUDED_FROM_TASKS:
                    count += 1
                    if target_version is None:
                        target_year, target_version = version.year, version.pk
    return {
        "visible": visible, "count": count,
        "year": target_year, "version": target_version,
    }


def portal_projection(request, *, finance=None):
    def load():
        return _portal_projection(request, finance=finance)

    return read_cached(request, "annualcycle-portal-projection", load)


def portal_visible(request, *, finance=None):
    return portal_projection(request, finance=finance)["visible"]


def navigation_allowed(request):
    """Menu visibility stays within the existing global finance read scope."""
    return bool(access.finance_permissions(request))


def task_count(request):
    return portal_projection(request)["count"]


def task_query(request):
    data = portal_projection(request)
    if data.get("year") is not None and data.get("version") is not None:
        return f"?jahr={data['year']}&version={data['version']}"
    return ""
