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


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def index(request):
    scopes = member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE)
    read, manage = scopes[member_admin.READ], scopes[member_admin.MANAGE]
    if read is not None and manage is not None and not (read or manage):
        raise PermissionDenied
    form = YearForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        if manage is not None:
            raise PermissionDenied
        if form.is_valid():
            try:
                campaign = colonies.create_year(request, **form.cleaned_data)
            except ValidationError as error:
                form.add_error(None, error)
            else:
                messages.success(request, "Meldejahr eingerichtet.")
                return redirect(reverse("member_admin:colony_index") + f"?jahr={campaign.pk}")
    members = member_admin.visible_from_scopes(read, manage)
    try:
        if request.GET.get("status") == "ueberfaellig" and not request.GET.get("jahr"):
            if manage is not None and not manage:
                raise PermissionDenied
            managed = member_admin.visible_from_scopes(manage, frozenset())
            year = colonies.overdue_years(managed, reporting_clock.today()).order_by("closes_on", "year").first()
            year = year or _selected_year(request)
        else:
            year = _selected_year(request)
    except ValidationError as error:
        return render(request, "members/colony_index.html", {"error": error.messages[0]}, status=400)
    overdue = request.GET.get("status") == "ueberfaellig"
    if overdue:
        if manage is not None and not manage:
            raise PermissionDenied
        members = member_admin.visible_from_scopes(manage, frozenset())
    rows = colonies.overview(members, year) if year else members.none()
    stats = colonies.totals(rows) if year else None
    missing = request.GET.get("status") == "fehlend"
    unconfirmed = request.GET.get("status") == "ungeklaert"
    optional = request.GET.get("status") == "freiwillig"
    if overdue and year and year.closes_on >= reporting_clock.today():
        rows = rows.none()
    elif (missing or overdue) and year:
        rows = rows.filter(report_required=True, reported_count__isnull=True)
    elif unconfirmed and year:
        rows = rows.filter(report_required__isnull=True)
    elif optional and year:
        rows = rows.filter(report_required=False)
    fee_grants = fee_access.global_permissions(request, codes=batch.CODES) if year else ()
    can_batch = bool(fee_grants)
    request_count = change_requests.pending(members).count() if batch.ADJUST in fee_grants else None
    if year:
        selection = AnnualSelection.objects.filter(member_id=OuterRef("pk"), campaign=year).order_by("-number")
        rows = rows.annotate(
            annual_choice=Subquery(selection.values("items")[:1]),
        )
        if can_batch:
            assessed = AnnualAssessment.objects.filter(member_id=OuterRef("pk"), campaign=year)
            corrected = AnnualCorrection.objects.filter(
                assessment__member_id=OuterRef("pk"), assessment__campaign=year,
            ).order_by("-pk")
            reported = ColonyCount.objects.filter(member_id=OuterRef("pk"), reporting_year=year)
            rows = rows.annotate(
                annual_id=Subquery(assessed.values("pk")[:1]),
                annual_amount=Coalesce(Subquery(corrected.values("amount_cents")[:1]),
                                       Subquery(assessed.values("amount_cents")[:1])),
                annual_revision=Coalesce(Subquery(corrected.values("colony_revision_id")[:1]),
                                         Subquery(assessed.values("colony_revision_id")[:1])),
                current_colony_revision=Subquery(reported.values("current_revision_id")[:1]),
            )
    page = Paginator(rows, 25).get_page(request.GET.get("page"))
    if can_batch:
        for item in page:
            item.annual_amount_label = presentation.money(item.annual_amount)
    query = request.GET.copy()
    query.pop("page", None)
    return render(request, "members/colony_index.html", {
        "years": colonies.reporting_years()[:100], "year": year, "stats": stats, "page_obj": page,
        "club_history": colony_history.club_history(timezone.localdate(), members=members),
        "club_history_scoped": not (manage is None if overdue else read is None or manage is None),
        "year_form": form if manage is None else None, "missing": missing, "filter_query": query.urlencode(),
        "can_batch": can_batch, "change_request_count": request_count,
        "today": reporting_clock.today(), "overdue": overdue, "can_manage_reports": manage is None or bool(manage),
        "deadline_note": entry_rules.COLONY_DEADLINE_NOTE,
        "deadline_warning": entry_rules.COLONY_DEADLINE_WARNING,
        "deadline_after_cutoff": bool(year and entry_rules.colony_deadline_after_cutoff(year.year, year.closes_on)),
        "late_report": entry_rules.late_report_state(
            year.year, year.closes_on, reporting_clock.today(),
        ) if year else None,
        "late_report_warning": entry_rules.COLONY_LATE_REPORT_WARNING if year and entry_rules.late_report_state(
            year.year, year.closes_on, reporting_clock.today(),
        )["late"] else "",
        "unconfirmed": unconfirmed, "optional": optional,
        "can_manage_types": type_admin.can_list(request) if stats and (stats["optional"] or stats["unconfirmed"]) else False,
    }, status=400 if request.method == "POST" else 200)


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


def _report_page(request, member, *, administrator, editable):
    if request.method == "POST" and not request.GET.get("jahr"):
        raise PermissionDenied
    try:
        year = _selected_year(request, own_member=member if not administrator and editable else None)
    except ValidationError as error:
        return render(request, "members/colony_report.html", {"error": error.messages[0]}, status=400)
    granted = fee_access.global_permissions(request, codes=batch.CODES) if administrator and year else ()
    can_issue = batch.GENERATE in granted
    can_adjust = batch.ADJUST in granted
    if request.method == "POST" and request.POST.get("action") == "issue":
        if not can_issue or request.POST.get("confirm") != "on":
            raise PermissionDenied
        route = reverse("member_admin:colony_member", args=[member.pk]) + f"?jahr={year.pk}"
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
    report = colonies.report_for(member, year) if year else None
    current = report.current_revision if report else None
    today = reporting_clock.today()
    member_at_reference = bool(year and colonies.membership_at_reference(member, year, administrator=administrator))
    eligible = member_at_reference and colonies.reporting_dates_allow(year, today, administrator=administrator)
    open_own_period = bool(year and colonies.reporting_deadline_open(year, today))
    direct_allowed = bool(editable and eligible and (administrator or open_own_period))
    reporting_rule = (
        colonies.required_at(type(member).objects.filter(pk=member.pk), year.reference_date)
        .values_list("report_required", flat=True).get() if year else None
    )
    issue_actor = request.user.pk if can_issue and request.method in {"GET", "HEAD"} else None
    state = annual.projection(member, year, issue_actor=issue_actor) if year and member_at_reference else None
    integrated = bool(state and state.get("schedule"))
    assessed = state["assessment"] if state else None
    request_allowed = bool(editable and eligible and integrated and assessed)
    if request.method == "POST" and request.POST.get("action") == "decide_change":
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
        return redirect(reverse("member_admin:colony_member", args=[member.pk]) + f"?jahr={year.pk}")
    if request.method == "POST" and request.POST.get("action") == "adjust":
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
        return redirect(reverse("member_admin:colony_member", args=[member.pk]) + f"?jahr={year.pk}")
    if request.method == "POST" and not direct_allowed:
        is_change_request_post = bool(
            not administrator and request_allowed
            and request.POST.get("action") in {"request", "preview"}
        )
        if not is_change_request_post:
            raise PermissionDenied
    current_option_labels = []
    labels = {}
    if assessed:
        labels = {line["item"]: line["label"] for line in assessed.lines}
        labels.update({item["id"]: item["label"] for item in state["options"]})
        if state["selection"]:
            current_option_labels = [labels.get(key, f"Tarifposition #{key}") for key in state["selection"].items]
    requests = list(change_requests.with_billing_state(
        assessed.change_requests.select_related("actor", "base_revision", "base_selection", "withdrawn_by"),
    ).order_by("-pk")[:5]) if assessed else []
    for item in requests:
        item.feedback_status = change_requests.status_label(item)
        item.billed_amount_label = presentation.money(item.billed_cents)
    delivery_history = notices.history(assessed, requests) if assessed and can_adjust else []
    pending_change = next((item for item in requests if item.status == "pending"), None)
    latest_correction = corrections.latest_for(assessed) if assessed else None
    unbilled_change = bool(assessed and (
        (current.pk if current else None) != (
            latest_correction.colony_revision_id if latest_correction else assessed.colony_revision_id
        ) or (state["selection"].pk if state["selection"] else None) != (
            latest_correction.selection_id if latest_correction else assessed.selection_id
        )
    ))
    if pending_change:
        pending_change.assessment = assessed
        change_requests.describe(
            pending_change, latest_correction.amount_cents if latest_correction else assessed.amount_cents, labels,
        )
    can_withdraw_change = bool(
        pending_change and pending_change.actor_id == request.user.pk
        and (not administrator and editable
             or administrator and member_admin.allowed(request, member, member_admin.MANAGE))
    )
    can_request_change = bool(request_allowed and not pending_change and not unbilled_change)
    show_change_form = bool(can_request_change and (request.GET.get("aenderung") == "1" or request.method == "POST"))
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
    preview_only = request.method == "POST" and (
        request.headers.get("X-Fee-Preview") == "1" or request.POST.get("action") == "preview"
    )
    if preview_only:
        if not integrated:
            raise PermissionDenied
        if form.is_valid():
            state = annual.projection(member, year, proposed=(form.cleaned_data["count"], form.cleaned_data["options"]))
        if request.headers.get("X-Fee-Preview") == "1":
            response = render(request, "members/annual_preview.html", {"annual": state, "report_form": form},
                              status=400 if state["error"] or form.errors else 200)
            response["X-Fee-Preview"] = "1"
            return response
    elif request.method == "POST" and form.is_valid():
        try:
            if integrated:
                if assessed and request.POST.get("action") != "request":
                    raise ValidationError("Abrechnung vorhanden. Bitte ausdrücklich einen Änderungsantrag stellen.")
                result = annual.record(
                    request, member, year, administrator=administrator, submission=form.cleaned_data,
                )
            else:
                if "schedule_id" in request.POST:
                    raise ValidationError("Der Jahrestarif ist nicht mehr verfügbar. Bitte neu laden.")
                colonies.record(request, year=year.pk, member_id=member.pk if administrator else None,
                                **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            if integrated and isinstance(result, AnnualChangeRequest):
                message = (
                    "Dieser Formularaufruf wurde bereits zurückgenommen; es wurde kein neuer Antrag eröffnet."
                    if result.status == "withdrawn"
                    else "Änderungsantrag eingereicht. Meldung und Abrechnung bleiben bis zur Prüfung unverändert."
                )
                messages.success(request, message)
            else:
                messages.success(request, "Jahresmeldung gespeichert." if integrated else "Völkermeldung gespeichert.")
            route = reverse("member_admin:colony_member", args=[member.pk]) if administrator else reverse("accounts:colonies")
            return redirect(route + f"?jahr={year.pk}")
    if integrated and form.is_bound and not preview_only:
        cleaned = getattr(form, "cleaned_data", {})
        state = annual.projection(member, year, proposed=(cleaned.get("count"), cleaned.get("options", [])))
    history = report.revisions.select_related("author").order_by("-number") if report else []
    page = Paginator(history, 25).get_page(request.GET.get("page"))
    entries = list(page.object_list)
    page.object_list = entries
    labels = audit_history.actor_labels(
        request, {item.author_id: item.author for item in entries}, reveal_account=editable,
    ) if administrator else {}
    for item in entries:
        item.author_label = labels.get(item.author_id, "Du" if item.author_id == request.user.pk else "Mitgliederverwaltung")
    correction = None
    correction_page = None
    if state and state["assessment"]:
        assessment = state["assessment"]
        correction = corrections.projection(assessment, current, state["selection"])
        if correction["change"]:
            change = correction["change"]
            correction.update(previous_label=presentation.money(change.previous),
                              total_label=presentation.money(change.total), delta_label=presentation.money(change.delta))
        latest = correction["latest"]
        if correction["release_plan"] and can_adjust:
            if payment_access.MANAGE not in payment_access.global_permissions(request):
                correction["error"] = "Die Beitragsminderung erfordert zusätzlich das Recht zur Zahlungsverwaltung."
            else:
                plan = correction["release_plan"]
                correction["release_token"] = corrections.release_token(
                    request.user, assessment, current, latest, correction["change"], plan,
                )
                correction["released_label"] = presentation.money(sum(row[2] for row in plan))
                correction["release_rows"] = [
                    {"payment_id": row[1], "allocation_id": row[0], "amount": presentation.money(row[2])}
                    for row in plan
                ]
        correction["current_total"] = presentation.money(latest.amount_cents if latest else assessment.amount_cents)
        receivable = latest.receivable if latest else assessment.receivable
        correction["outstanding"] = presentation.money(balances.outstanding(receivable) if receivable else 0)
        correction_page = Paginator(
            assessment.corrections.select_related("actor", "colony_revision").order_by("-pk"), 25,
        ).get_page(request.GET.get("correction_page"))
        for item in correction_page:
            item.amount_label = presentation.money(item.amount_cents)
            item.delta_label = presentation.money(item.delta_cents)
    late_report = entry_rules.late_report_state(
        year.pk, year.closes_on, today,
    ) if year else None
    return render(request, "members/colony_report.html", {
        "late_report": late_report,
        "late_report_warning": entry_rules.COLONY_LATE_REPORT_WARNING if late_report and late_report["late"] else "",
        "correction": correction, "correction_page": correction_page, "can_adjust": can_adjust,
        "member": member, "administrator": administrator, "years": colonies.reporting_years()[:100],
        "year": year, "current": current,
        "report_form": form if show_change_form or (direct_allowed and not assessed) else None,
        "change_requests": requests, "pending_change": pending_change, "can_request_change": can_request_change, "unbilled_change": unbilled_change,
        "can_withdraw_change": can_withdraw_change,
        "current_option_labels": current_option_labels, "delivery_history": delivery_history,
        "reporting_rule": reporting_rule, "member_at_reference": member_at_reference,
        "annual": state, "integrated": integrated,
        "assessment_amount": presentation.money(state["assessment"].amount_cents)
        if state and state["assessment"] else None,
        "editable": editable, "today": today,
        "deadline_note": entry_rules.COLONY_DEADLINE_NOTE,
        "deadline_warning": entry_rules.COLONY_DEADLINE_WARNING,
        "deadline_after_cutoff": bool(year and entry_rules.colony_deadline_after_cutoff(year.year, year.closes_on)),
        "page_obj": page, "filter_query": f"jahr={year.pk}" if year else "",
    }, status=400 if request.method == "POST" and not preview_only else 200)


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
