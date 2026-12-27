import uuid

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from accounts import mfa
from accounts.audit_display import snapshot_changes
from fees import access as fee_access
from fees import annual, batch, change_requests, corrections, notices, presentation
from fees.models import AnnualAssessment, AnnualChangeRequest, AnnualCorrection, AnnualSelection
from payments import access as payment_access
from payments import balances

from . import (
    audit_history,
    colonies,
    colony_history,
    entry_rules,
    member_admin,
    profile,
    reporting_clock,
    type_admin,
)
from .models import ColonyCount


def date_field(label):
    return forms.DateField(label=label, widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                           input_formats=["%Y-%m-%d"])


class YearForm(forms.Form):
    year = forms.IntegerField(label="Meldejahr", min_value=1900, max_value=9999)
    reference_date = date_field("Stichtag der Völkerzahl")
    opens_on = date_field("Meldebeginn")
    closes_on = date_field("Meldefrist (einschließlich)")
    notify_on_creation = forms.BooleanField(label="E-Mail bei Anlage", required=False, initial=True)
    reminder_days = forms.IntegerField(label="Erinnerung Tage vor Fristende (0 = aus)", min_value=0,
                                       max_value=30, initial=7, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["closes_on"].help_text = entry_rules.COLONY_DEADLINE_HELP

    def clean_reminder_days(self):
        value = self.cleaned_data["reminder_days"]
        return 7 if value is None else value


class YearEditForm(YearForm):
    year = None
    expected = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    reason = forms.CharField(label="Begründung der Änderung", max_length=300)


class ReportForm(forms.Form):
    expected = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    count = forms.IntegerField(label="Völkerzahl", min_value=0, max_value=colonies.MAX_COUNT)
    reason = forms.CharField(
        label="Grund / Nachweis", required=False, max_length=300,
        help_text="Pflicht bei Korrekturen, später Erfassung/Nachmeldung und Erfassung durch die Verwaltung.",
    )
    late_report_exception = forms.BooleanField(
        label=entry_rules.COLONY_LATE_REPORT_LABEL, required=False,
        help_text=entry_rules.COLONY_LATE_REPORT_HELP,
    )


class AnnualReportForm(ReportForm):
    expected_selection = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    schedule_id = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    submission_id = forms.UUIDField(required=False, widget=forms.HiddenInput)
    options = forms.TypedMultipleChoiceField(required=False, coerce=int, widget=forms.CheckboxSelectMultiple)

    def __init__(self, state, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["count"].required = state["required"]
        self.fields["options"].choices = [(item["id"], item["label"]) for item in state["options"]]


class ChangeDecisionForm(forms.Form):
    key = forms.IntegerField(min_value=1)
    outcome = forms.ChoiceField(choices=[("approved", "Freigeben"), ("rejected", "Ablehnen")])
    reason = forms.CharField(max_length=300)


class ChangeWithdrawalForm(forms.Form):
    key = forms.IntegerField(min_value=1)
    confirm = forms.BooleanField()


class CorrectionForm(forms.Form):
    expected_revision = forms.IntegerField(min_value=1)
    expected_previous = forms.IntegerField(min_value=0)
    reason = forms.CharField(max_length=300)
    release_token_value = forms.CharField(required=False, max_length=32768)


def _selected_year(request, *, own_member=None):
    years = colonies.reporting_years()
    value = request.GET.get("jahr")
    if value is None:
        if own_member is not None:
            pending = colonies.missing_own_years(own_member, colonies.open_years(reporting_clock.today()))
            first = pending.order_by("closes_on", "year").first()
            if first:
                return first
            opened = colonies.open_years(reporting_clock.today()).first()
            if opened:
                return opened
        return years.first()
    if not value.isascii() or not value.isdecimal() or len(value) != 4:
        raise ValidationError("Ungültiges Meldejahr.")
    return get_object_or_404(years, pk=int(value))


def _withdraw_change_post(request, member, year, *, administrator):
    form = ChangeWithdrawalForm(request.POST)
    if form.is_valid():
        try:
            change_requests.withdraw(request, member, year, key=form.cleaned_data["key"])
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        else:
            messages.success(request, "Änderungsantrag vor der Entscheidung zurückgenommen.")
    else:
        messages.error(request, "Bitte die Rücknahme bestätigen.")
    route = reverse("member_admin:colony_member", args=[member.pk]) if administrator else reverse("accounts:colonies")
    return redirect(route + f"?jahr={year.pk}")


def _colony_index_year_form(request, manage):
    form = YearForm(request.POST if request.method == "POST" else None)
    if request.method != "POST":
        return form, None
    if manage is not None:
        raise PermissionDenied
    if form.is_valid():
        try:
            campaign = colonies.create_year(request, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Meldejahr eingerichtet.")
            return form, redirect(reverse("member_admin:colony_index") + f"?jahr={campaign.pk}")
    return form, None


def _colony_index_year(request, *, manage):
    if request.GET.get("status") == "ueberfaellig" and not request.GET.get("jahr"):
        if manage is not None and not manage:
            raise PermissionDenied
        managed = member_admin.visible_from_scopes(manage, frozenset())
        year = colonies.overdue_years(managed, reporting_clock.today()).order_by("closes_on", "year").first()
        return year or _selected_year(request)
    return _selected_year(request)


def _colony_index_filter_flags(request):
    status = request.GET.get("status")
    return (
        status == "ueberfaellig", status == "fehlend",
        status == "ungeklaert", status == "freiwillig",
    )


def _colony_index_overdue_members(members, manage, overdue):
    if not overdue:
        return members
    if manage is not None and not manage:
        raise PermissionDenied
    return member_admin.visible_from_scopes(manage, frozenset())


def _colony_index_overview(members, year):
    if not year:
        return members.none(), None
    rows = colonies.overview(members, year)
    return rows, colonies.totals(rows)


def _colony_index_visible_rows(rows, year, flags):
    overdue, missing, unconfirmed, optional = flags
    if not year:
        return rows
    if overdue and year.closes_on >= reporting_clock.today():
        return rows.none()
    if missing or overdue:
        return rows.filter(report_required=True, reported_count__isnull=True)
    if unconfirmed:
        return rows.filter(report_required__isnull=True)
    if optional:
        return rows.filter(report_required=False)
    return rows


def _colony_index_batch_state(request, members, *, year):
    fee_grants = fee_access.global_permissions(request, codes=batch.CODES) if year else ()
    can_batch = bool(fee_grants)
    request_count = change_requests.pending(members).count() if batch.ADJUST in fee_grants else None
    return can_batch, request_count


def _colony_index_annotations(rows, year, *, can_batch):
    if not year:
        return rows
    selection = AnnualSelection.objects.filter(member_id=OuterRef("pk"), campaign=year).order_by("-number")
    rows = rows.annotate(
        annual_choice=Subquery(selection.values("items")[:1]),
    )
    if not can_batch:
        return rows
    assessed = AnnualAssessment.objects.filter(member_id=OuterRef("pk"), campaign=year)
    corrected = AnnualCorrection.objects.filter(
        assessment__member_id=OuterRef("pk"), assessment__campaign=year,
    ).order_by("-pk")
    reported = ColonyCount.objects.filter(member_id=OuterRef("pk"), reporting_year=year)
    return rows.annotate(
        annual_id=Subquery(assessed.values("pk")[:1]),
        annual_amount=Coalesce(Subquery(corrected.values("amount_cents")[:1]),
                               Subquery(assessed.values("amount_cents")[:1])),
        annual_revision=Coalesce(Subquery(corrected.values("colony_revision_id")[:1]),
                                 Subquery(assessed.values("colony_revision_id")[:1])),
        current_colony_revision=Subquery(reported.values("current_revision_id")[:1]),
    )


def _colony_index_deadlines(year):
    return {
        "deadline_after_cutoff": bool(year and entry_rules.colony_deadline_after_cutoff(year.year, year.closes_on)),
        "late_report": entry_rules.late_report_state(
            year.year, year.closes_on, reporting_clock.today(),
        ) if year else None,
        "late_report_warning": entry_rules.COLONY_LATE_REPORT_WARNING if year and entry_rules.late_report_state(
            year.year, year.closes_on, reporting_clock.today(),
        )["late"] else "",
    }


def _colony_index_context(request, state):
    read, manage = state["read"], state["manage"]
    year, stats, page, form = state["year"], state["stats"], state["page"], state["form"]
    flags, members = state["flags"], state["members"]
    overdue, missing, unconfirmed, optional = flags
    return {
        "years": colonies.reporting_years()[:100],
        "year": year, "stats": stats, "page_obj": page,
        "club_history": colony_history.club_history(timezone.localdate(), members=members),
        "club_history_scoped": not (manage is None if overdue else read is None or manage is None),
        "year_form": form if manage is None else None,
        "missing": missing, "filter_query": state["query"].urlencode(),
        "can_batch": state["can_batch"], "change_request_count": state["request_count"],
        "today": reporting_clock.today(), "overdue": overdue,
        "can_manage_reports": manage is None or bool(manage),
        "deadline_note": entry_rules.COLONY_DEADLINE_NOTE,
        "deadline_warning": entry_rules.COLONY_DEADLINE_WARNING,
        **_colony_index_deadlines(year),
        "unconfirmed": unconfirmed, "optional": optional,
        "can_manage_types": type_admin.can_list(request) if stats and (
            stats["optional"] or stats["unconfirmed"]
        ) else False,
    }


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def index(request):
    scopes = member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE)
    read, manage = scopes[member_admin.READ], scopes[member_admin.MANAGE]
    if read is not None and manage is not None and not (read or manage):
        raise PermissionDenied
    form, response = _colony_index_year_form(request, manage)
    if response is not None:
        return response
    members = member_admin.visible_from_scopes(read, manage)
    try:
        year = _colony_index_year(request, manage=manage)
    except ValidationError as error:
        return render(request, "members/colony_index.html", {"error": error.messages[0]}, status=400)
    flags = _colony_index_filter_flags(request)
    overdue = flags[0]
    members = _colony_index_overdue_members(members, manage, overdue)
    rows, stats = _colony_index_overview(members, year)
    rows = _colony_index_visible_rows(rows, year, flags)
    can_batch, request_count = _colony_index_batch_state(request, members, year=year)
    rows = _colony_index_annotations(rows, year, can_batch=can_batch)
    page = Paginator(rows, 25).get_page(request.GET.get("page"))
    if can_batch:
        for item in page:
            item.annual_amount_label = presentation.money(item.annual_amount)
    query = request.GET.copy()
    query.pop("page", None)
    state = {
        "read": read, "manage": manage, "year": year, "stats": stats, "page": page,
        "form": form, "flags": flags, "members": members, "can_batch": can_batch,
        "request_count": request_count, "query": query,
    }
    return render(request, "members/colony_index.html", _colony_index_context(request, state),
                  status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def year_edit(request, year):
    if member_admin.actor_for(request) is None or member_admin.scopes(request, member_admin.MANAGE) is not None:
        raise PermissionDenied
    campaign = get_object_or_404(colonies.reporting_years(), pk=year)
    initial = {field: getattr(campaign, field) for field in colonies.YEAR_FIELDS}
    initial["expected"] = colonies.year_revision(campaign)
    form = YearEditForm(request.POST if request.method == "POST" else None, initial=initial)
    locked = (campaign.reports.exists() or campaign.annualselection_set.exists()
              or campaign.annualassessment_set.exists())
    if locked:
        form.fields["reference_date"].disabled = True
        form.fields["reference_date"].help_text = "Nach der ersten Meldung nicht mehr änderbar."
    if request.method == "POST" and form.is_valid():
        try:
            if locked and request.POST.get("reference_date", campaign.reference_date.isoformat()) != campaign.reference_date.isoformat():
                raise ValidationError("Der Stichtag ist nach der ersten Meldung nicht mehr änderbar.")
            colonies.update_year(request, year=year, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Meldejahr gespeichert.")
            return redirect(reverse("member_admin:colony_index") + f"?jahr={year}")
    page = Paginator(campaign.changes.select_related("actor").order_by("-pk"), 20).get_page(request.GET.get("page"))
    events = list(page.object_list)
    labels = audit_history.actor_labels(request, {event.actor_id: event.actor for event in events},
                                        reveal_account=True)
    entries = [{
        "title": "Meldejahr geändert", "actor": labels[event.actor_id], "created_at": event.created_at,
        "target": f"Meldejahr {year}", "notes": [
            {"label": "Grund", "value": event.reason},
            {"label": "Fachliche Abgrenzung", "value": entry_rules.COLONY_DEADLINE_SCOPE},
        ],
        "changes": snapshot_changes(event.before, event.after, colonies.YEAR_FIELDS),
    } for event in events]
    bound_deadline = getattr(form, "cleaned_data", {}).get("closes_on") if form.is_bound else None
    late_report = entry_rules.late_report_state(
        campaign.pk, bound_deadline or campaign.closes_on, reporting_clock.today(),
    )
    return render(request, "members/colony_year_edit.html", {
        "year": campaign, "form": form, "entries": entries, "audit_page": page,
        "deadline_note": entry_rules.COLONY_DEADLINE_NOTE,
        "deadline_warning": entry_rules.COLONY_DEADLINE_WARNING,
        "deadline_after_cutoff": entry_rules.colony_deadline_after_cutoff(
            campaign.pk, bound_deadline or campaign.closes_on,
        ),
        "late_report": late_report,
        "late_report_warning": entry_rules.COLONY_LATE_REPORT_WARNING if late_report["late"] else "",
    }, status=400 if request.method == "POST" else 200)


def _colony_member_report_route(member, year):
    return reverse("member_admin:colony_member", args=[member.pk]) + f"?jahr={year.pk}"


def _report_issue_post(request, member, year, *, can_issue):
    if request.method != "POST" or request.POST.get("action") != "issue":
        return None
    if not can_issue or request.POST.get("confirm") != "on":
        raise PermissionDenied
    route = _colony_member_report_route(member, year)
    try:
        created = annual.issue(
            request, member, year, token=request.POST.get("issue_preview", ""),
            confirm_options=request.POST.get("confirm_options") == "on",
        )
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
        return redirect(route)
    messages.success(request, "Jahresabrechnung erstellt." if created else "Jahresabrechnung liegt bereits vor.")
    return redirect(route)


def _report_year(request, member, *, administrator, editable):
    try:
        own_member = member if not administrator and editable else None
        return _selected_year(request, own_member=own_member), None
    except ValidationError as error:
        return None, error.messages[0]


def _report_permissions(request, year, *, administrator):
    granted = fee_access.global_permissions(request, codes=batch.CODES) if administrator and year else ()
    return batch.GENERATE in granted, batch.ADJUST in granted


def _report_record_state(member, year):
    report = colonies.report_for(member, year) if year else None
    current = report.current_revision if report else None
    return report, current


def _report_eligibility(member, year, today, *, administrator, editable):
    member_at_reference = bool(year and colonies.membership_at_reference(member, year, administrator=administrator))
    eligible = member_at_reference and colonies.reporting_dates_allow(year, today, administrator=administrator)
    open_own_period = bool(year and colonies.reporting_deadline_open(year, today))
    direct_allowed = bool(editable and eligible and (administrator or open_own_period))
    return member_at_reference, eligible, direct_allowed


def _reporting_rule(member, year):
    if not year:
        return None
    return (
        colonies.required_at(type(member).objects.filter(pk=member.pk), year.reference_date)
        .values_list("report_required", flat=True).get()
    )


def _annual_report_state(request, member, year, member_at_reference, *, can_issue):
    issue_actor = request.user.pk if can_issue and request.method in {"GET", "HEAD"} else None
    state = annual.projection(member, year, issue_actor=issue_actor) if year and member_at_reference else None
    integrated = bool(state and state.get("schedule"))
    assessed = state["assessment"] if state else None
    return state, integrated, assessed


def _report_request_allowed(editable, eligible, integrated, assessed):
    return bool(editable and eligible and integrated and assessed)


def _report_decision_post(request, member, year, *, can_adjust):
    if request.method != "POST" or request.POST.get("action") != "decide_change":
        return None
    if not can_adjust or request.POST.get("confirm") != "on":
        raise PermissionDenied
    decision = ChangeDecisionForm(request.POST)
    if decision.is_valid():
        try:
            change_requests.decide(request, member, year, **decision.cleaned_data)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        else:
            messages.success(request, "Änderungsantrag entschieden. Eine Beitragskorrektur ist separat abzurechnen.")
    else:
        messages.error(request, "Bitte eine gültige Entscheidung und Begründung angeben.")
    return redirect(_colony_member_report_route(member, year))


def _report_adjust_post(request, member, year, *, can_adjust):
    if request.method != "POST" or request.POST.get("action") != "adjust":
        return None
    if not can_adjust or request.POST.get("confirm") != "on":
        raise PermissionDenied
    form = CorrectionForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Bitte gültige Korrekturangaben und eine Begründung angeben.")
    else:
        try:
            corrections.apply(request, member, year, **form.cleaned_data)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        else:
            messages.success(request, "Nachmeldung als Korrekturposten erfasst.")
    return redirect(_colony_member_report_route(member, year))


def _require_report_post_allowed(request, *, administrator, direct_allowed, request_allowed):
    if request.method != "POST" or direct_allowed:
        return
    is_change_request_post = bool(
        not administrator and request_allowed
        and request.POST.get("action") in {"request", "preview"}
    )
    if not is_change_request_post:
        raise PermissionDenied


def _report_change_posts(request, report_page):
    member, year = report_page["member"], report_page["year"]
    can_adjust = report_page["can_adjust"]
    decide_response = _report_decision_post(request, member, year, can_adjust=can_adjust)
    if decide_response is not None:
        return decide_response
    adjust_response = _report_adjust_post(request, member, year, can_adjust=can_adjust)
    if adjust_response is not None:
        return adjust_response
    _require_report_post_allowed(
        request, administrator=report_page["administrator"],
        direct_allowed=report_page["direct_allowed"], request_allowed=report_page["request_allowed"],
    )
    return None


def _report_option_labels(state, assessed):
    current_option_labels = []
    labels = {}
    if assessed:
        labels = {line["item"]: line["label"] for line in assessed.lines}
        labels.update({item["id"]: item["label"] for item in state["options"]})
        if state["selection"]:
            current_option_labels = [labels.get(key, f"Tarifposition #{key}") for key in state["selection"].items]
    return labels, current_option_labels


def _report_change_requests(assessed, labels, *, can_adjust):
    requests = list(change_requests.with_billing_state(
        assessed.change_requests.select_related("actor", "base_revision", "base_selection", "withdrawn_by"),
    ).order_by("-pk")[:5]) if assessed else []
    for item in requests:
        item.feedback_status = change_requests.status_label(item)
        item.billed_amount_label = presentation.money(item.billed_cents)
    delivery_history = notices.history(assessed, requests) if assessed and can_adjust else []
    pending_change = next((item for item in requests if item.status == "pending"), None)
    return requests, delivery_history, pending_change


def _report_has_unbilled_change(assessed, current, state, latest_correction):
    if not assessed:
        return False
    current_revision_id = current.pk if current else None
    expected_revision_id = (
        latest_correction.colony_revision_id if latest_correction else assessed.colony_revision_id
    )
    if current_revision_id != expected_revision_id:
        return True
    current_selection_id = state["selection"].pk if state["selection"] else None
    expected_selection_id = latest_correction.selection_id if latest_correction else assessed.selection_id
    return current_selection_id != expected_selection_id


def _describe_pending_change(pending_change, assessed, latest_correction, labels):
    if not pending_change:
        return
    pending_change.assessment = assessed
    change_requests.describe(
        pending_change, latest_correction.amount_cents if latest_correction else assessed.amount_cents, labels,
    )


def _report_change_overview(state, current, *, can_adjust):
    assessed = state["assessment"] if state else None
    labels, current_option_labels = _report_option_labels(state, assessed)
    requests, delivery_history, pending_change = _report_change_requests(
        assessed, labels, can_adjust=can_adjust,
    )
    latest_correction = corrections.latest_for(assessed) if assessed else None
    unbilled_change = _report_has_unbilled_change(assessed, current, state, latest_correction)
    _describe_pending_change(pending_change, assessed, latest_correction, labels)
    return {
        "current_option_labels": current_option_labels, "requests": requests,
        "delivery_history": delivery_history, "pending_change": pending_change,
        "unbilled_change": unbilled_change,
    }


def _report_change_withdrawable(request, member, pending_change, *, administrator, editable):
    return bool(
        pending_change and pending_change.actor_id == request.user.pk
        and (not administrator and editable
             or administrator and member_admin.allowed(request, member, member_admin.MANAGE))
    )


def _report_change_visibility(request, request_allowed, pending_change, unbilled_change):
    can_request_change = bool(request_allowed and not pending_change and not unbilled_change)
    show_change_form = bool(
        can_request_change and (request.GET.get("aenderung") == "1" or request.method == "POST")
    )
    return can_request_change, show_change_form


def _report_form(request, current, state, *, integrated, administrator):
    initial = {"expected": current.pk if current else 0, "count": current.count if current else None}
    bound = request.POST if request.method == "POST" else None
    if integrated:
        initial.update(
            expected_selection=state["selection"].pk if state["selection"] else 0,
            schedule_id=state["schedule"].pk,
            submission_id=uuid.uuid4(),
            options=[item["id"] for item in state["options"] if item["selected"]],
        )
        form = AnnualReportForm(state, bound, initial=initial)
    else:
        form = ReportForm(bound, initial=initial)
    if not administrator:
        # Members cannot self-confirm the internal 30.09 increase exception.
        form.fields.pop("late_report_exception", None)
    return form


def _report_preview(request, form, report_page):
    preview_only = request.method == "POST" and (
        request.headers.get("X-Fee-Preview") == "1" or request.POST.get("action") == "preview"
    )
    if not preview_only:
        return None, report_page["state"], False
    if not report_page["integrated"]:
        raise PermissionDenied
    state = report_page["state"]
    if form.is_valid():
        state = annual.projection(
            report_page["member"], report_page["year"],
            proposed=(form.cleaned_data["count"], form.cleaned_data["options"]),
        )
    if request.headers.get("X-Fee-Preview") == "1":
        response = render(request, "members/annual_preview.html", {"annual": state, "report_form": form},
                          status=400 if state["error"] or form.errors else 200)
        response["X-Fee-Preview"] = "1"
        return response, state, True
    return None, state, True


def _perform_report_record(request, form, report_page):
    member, year = report_page["member"], report_page["year"]
    integrated = report_page["integrated"]
    administrator, assessed = report_page["administrator"], report_page["assessed"]
    if integrated:
        if assessed and request.POST.get("action") != "request":
            raise ValidationError("Abrechnung vorhanden. Bitte ausdrücklich einen Änderungsantrag stellen.")
        return annual.record(request, member, year, administrator=administrator, submission=form.cleaned_data)
    if "schedule_id" in request.POST:
        raise ValidationError("Der Jahrestarif ist nicht mehr verfügbar. Bitte neu laden.")
    colonies.record(request, year=year.pk, member_id=member.pk if administrator else None, **form.cleaned_data)
    return None


def _report_record_success(request, result, report_page):
    member, year = report_page["member"], report_page["year"]
    integrated, administrator = report_page["integrated"], report_page["administrator"]
    if integrated and isinstance(result, AnnualChangeRequest):
        message = (
            "Dieser Formularaufruf wurde bereits zurückgenommen; es wurde kein neuer Antrag eröffnet."
            if result.status == "withdrawn"
            else "Änderungsantrag eingereicht. Meldung und Abrechnung bleiben bis zur Prüfung unverändert."
        )
        messages.success(request, message)
    else:
        messages.success(request, "Jahresmeldung gespeichert." if integrated else "Völkermeldung gespeichert.")
    route = (
        reverse("member_admin:colony_member", args=[member.pk])
        if administrator else reverse("accounts:colonies")
    )
    return redirect(route + f"?jahr={year.pk}")


def _report_record(request, form, report_page):
    if request.method != "POST" or not form.is_valid():
        return None
    try:
        result = _perform_report_record(request, form, report_page)
    except ValidationError as error:
        form.add_error(None, error)
        return None
    return _report_record_success(request, result, report_page)


def _refresh_report_state(report_page, form, preview_only):
    if not (report_page["integrated"] and form.is_bound and not preview_only):
        return report_page["state"]
    cleaned = getattr(form, "cleaned_data", {})
    return annual.projection(
        report_page["member"], report_page["year"],
        proposed=(cleaned.get("count"), cleaned.get("options", [])),
    )


def _report_submission_phase(request, report_page):
    form = _report_form(
        request, report_page["current"], report_page["state"],
        integrated=report_page["integrated"], administrator=report_page["administrator"],
    )
    preview_response, state, preview_only = _report_preview(request, form, report_page)
    report_page["state"] = state
    if preview_response is not None:
        return preview_response, preview_only
    if not preview_only:
        record_response = _report_record(request, form, report_page)
        if record_response is not None:
            return record_response, preview_only
    report_page["form"] = form
    report_page["preview_only"] = preview_only
    report_page["state"] = _refresh_report_state(report_page, form, preview_only)
    return None, preview_only


def _report_history(request, report_page):
    report = report_page["report"]
    history = report.revisions.select_related("author").order_by("-number") if report else []
    page = Paginator(history, 25).get_page(request.GET.get("page"))
    entries = list(page.object_list)
    page.object_list = entries
    if report_page["administrator"]:
        labels = audit_history.actor_labels(
            request, {item.author_id: item.author for item in entries},
            reveal_account=report_page["editable"],
        )
    else:
        labels = {}
    for item in entries:
        item.author_label = labels.get(
            item.author_id, "Du" if item.author_id == request.user.pk else "Mitgliederverwaltung",
        )
    return page


def _report_correction_labels(correction):
    change = correction["change"]
    if not change:
        return
    correction.update(
        previous_label=presentation.money(change.previous),
        total_label=presentation.money(change.total), delta_label=presentation.money(change.delta),
    )


def _report_correction_release(request, correction, assessment, current, latest):
    if payment_access.MANAGE not in payment_access.global_permissions(request):
        correction["error"] = "Die Beitragsminderung erfordert zusätzlich das Recht zur Zahlungsverwaltung."
        return
    plan = correction["release_plan"]
    correction["release_token"] = corrections.release_token(
        request.user, assessment, current, latest, correction["change"], plan,
    )
    correction["released_label"] = presentation.money(sum(row[2] for row in plan))
    correction["release_rows"] = [
        {"payment_id": row[1], "allocation_id": row[0], "amount": presentation.money(row[2])}
        for row in plan
    ]


def _report_correction_values(correction, assessment, latest):
    correction["current_total"] = presentation.money(latest.amount_cents if latest else assessment.amount_cents)
    receivable = latest.receivable if latest else assessment.receivable
    correction["outstanding"] = presentation.money(balances.outstanding(receivable) if receivable else 0)


def _report_correction_page(request, assessment):
    page = Paginator(
        assessment.corrections.select_related("actor", "colony_revision").order_by("-pk"), 25,
    ).get_page(request.GET.get("correction_page"))
    for item in page:
        item.amount_label = presentation.money(item.amount_cents)
        item.delta_label = presentation.money(item.delta_cents)
    return page


def _report_correction_context(request, report_page):
    state = report_page["state"]
    if not (state and state["assessment"]):
        return None, None
    assessment = state["assessment"]
    correction = corrections.projection(assessment, report_page["current"], state["selection"])
    if correction["change"]:
        _report_correction_labels(correction)
    latest = correction["latest"]
    if correction["release_plan"] and report_page["can_adjust"]:
        _report_correction_release(request, correction, assessment, report_page["current"], latest)
    _report_correction_values(correction, assessment, latest)
    return correction, _report_correction_page(request, assessment)


def _report_late_report(year, today):
    late_report = entry_rules.late_report_state(year.pk, year.closes_on, today) if year else None
    warning = entry_rules.COLONY_LATE_REPORT_WARNING if late_report and late_report["late"] else ""
    return late_report, warning


def _report_form_context(report_page):
    if report_page["show_change_form"] or (
        report_page["direct_allowed"] and not report_page["assessed"]
    ):
        return report_page["form"]
    return None


def _report_assessment_amount(state):
    if state and state["assessment"]:
        return presentation.money(state["assessment"].amount_cents)
    return None


def _report_deadline_after_cutoff(year):
    return bool(year and entry_rules.colony_deadline_after_cutoff(year.year, year.closes_on))


def _report_filter_query(year):
    return f"jahr={year.pk}" if year else ""


def _report_render_context(report_page):
    year = report_page["year"]
    late_report, late_report_warning = _report_late_report(year, report_page["today"])
    return {
        "late_report": late_report,
        "late_report_warning": late_report_warning,
        "correction": report_page["correction"], "correction_page": report_page["correction_page"],
        "can_adjust": report_page["can_adjust"],
        "member": report_page["member"], "administrator": report_page["administrator"],
        "years": colonies.reporting_years()[:100],
        "year": year, "current": report_page["current"],
        "report_form": _report_form_context(report_page),
        "change_requests": report_page["requests"], "pending_change": report_page["pending_change"],
        "can_request_change": report_page["can_request_change"], "unbilled_change": report_page["unbilled_change"],
        "can_withdraw_change": report_page["can_withdraw_change"],
        "current_option_labels": report_page["current_option_labels"],
        "delivery_history": report_page["delivery_history"],
        "reporting_rule": report_page["reporting_rule"],
        "member_at_reference": report_page["member_at_reference"],
        "annual": report_page["state"], "integrated": report_page["integrated"],
        "assessment_amount": _report_assessment_amount(report_page["state"]),
        "editable": report_page["editable"], "today": report_page["today"],
        "deadline_note": entry_rules.COLONY_DEADLINE_NOTE,
        "deadline_warning": entry_rules.COLONY_DEADLINE_WARNING,
        "deadline_after_cutoff": _report_deadline_after_cutoff(year),
        "page_obj": report_page["history_page"], "filter_query": _report_filter_query(year),
    }


def _report_page(request, member, *, administrator, editable):
    if request.method == "POST" and not request.GET.get("jahr"):
        raise PermissionDenied
    year, year_error = _report_year(request, member, administrator=administrator, editable=editable)
    if year_error is not None:
        return render(request, "members/colony_report.html", {"error": year_error}, status=400)
    can_issue, can_adjust = _report_permissions(request, year, administrator=administrator)
    issue_response = _report_issue_post(request, member, year, can_issue=can_issue)
    if issue_response is not None:
        return issue_response
    report, current = _report_record_state(member, year)
    today = reporting_clock.today()
    member_at_reference, eligible, direct_allowed = _report_eligibility(
        member, year, today, administrator=administrator, editable=editable,
    )
    reporting_rule = _reporting_rule(member, year)
    state, integrated, assessed = _annual_report_state(
        request, member, year, member_at_reference, can_issue=can_issue,
    )
    request_allowed = _report_request_allowed(editable, eligible, integrated, assessed)
    report_page = {
        "member": member, "year": year, "administrator": administrator, "editable": editable,
        "can_adjust": can_adjust, "report": report, "current": current, "today": today,
        "member_at_reference": member_at_reference, "eligible": eligible,
        "direct_allowed": direct_allowed, "reporting_rule": reporting_rule,
        "state": state, "integrated": integrated, "assessed": assessed,
        "request_allowed": request_allowed,
    }
    change_response = _report_change_posts(request, report_page)
    if change_response is not None:
        return change_response
    report_page.update(_report_change_overview(state, current, can_adjust=can_adjust))
    report_page["can_withdraw_change"] = _report_change_withdrawable(
        request, member, report_page["pending_change"],
        administrator=administrator, editable=editable,
    )
    can_request_change, show_change_form = _report_change_visibility(
        request, request_allowed, report_page["pending_change"], report_page["unbilled_change"],
    )
    report_page.update(can_request_change=can_request_change, show_change_form=show_change_form)
    response, preview_only = _report_submission_phase(request, report_page)
    if response is not None:
        return response
    report_page["history_page"] = _report_history(request, report_page)
    report_page["correction"], report_page["correction_page"] = _report_correction_context(
        request, report_page,
    )
    return render(request, "members/colony_report.html", _report_render_context(report_page),
                  status=400 if request.method == "POST" and not preview_only else 200)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def own(request):
    user = mfa.current_account(request)
    member = profile.authorized_member(request, user)
    if member is None:
        raise PermissionDenied
    editable = colonies.own_editable(request) is not None
    if request.method == "POST" and request.POST.get("action") == "withdraw_change":
        year = _selected_year(request, own_member=member if editable else None)
        if year is None:
            raise PermissionDenied
        return _withdraw_change_post(request, member, year, administrator=False)
    return _report_page(request, member, administrator=False, editable=editable)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def member_report(request, key):
    member = get_object_or_404(member_admin.visible(request), pk=key)
    editable = member_admin.allowed(request, member, member_admin.MANAGE)
    if not editable and not member_admin.allowed(request, member, member_admin.READ):
        raise PermissionDenied
    if request.method == "POST" and request.POST.get("action") == "withdraw_change":
        year = _selected_year(request)
        if year is None:
            raise PermissionDenied
        return _withdraw_change_post(request, member, year, administrator=True)
    return _report_page(request, member, administrator=True, editable=editable)
