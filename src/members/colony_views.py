from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from accounts import mfa
from accounts.audit_display import snapshot_changes

from . import audit_history, colonies, colony_history, member_admin, profile, type_admin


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
    reason = forms.CharField(label="Grund / Nachweis", required=False, max_length=300,
                             help_text="Pflicht bei Korrekturen und Erfassung durch die Verwaltung.")


def _selected_year(request, *, own_member=None):
    years = colonies.reporting_years()
    value = request.GET.get("jahr")
    if value is None:
        if own_member is not None:
            pending = colonies.missing_own_years(own_member, colonies.open_years(timezone.localdate()))
            first = pending.order_by("closes_on", "year").first()
            if first:
                return first
            opened = colonies.open_years(timezone.localdate()).first()
            if opened:
                return opened
        return years.first()
    if not value.isascii() or not value.isdecimal() or len(value) != 4:
        raise ValidationError("Ungültiges Meldejahr.")
    return get_object_or_404(years, pk=int(value))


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
            year = colonies.overdue_years(managed, timezone.localdate()).order_by("closes_on", "year").first()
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
    if overdue and year and year.closes_on >= timezone.localdate():
        rows = rows.none()
    elif (missing or overdue) and year:
        rows = rows.filter(report_required=True, reported_count__isnull=True)
    elif unconfirmed and year:
        rows = rows.filter(report_required__isnull=True)
    elif optional and year:
        rows = rows.filter(report_required=False)
    page = Paginator(rows, 25).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    return render(request, "members/colony_index.html", {
        "years": colonies.reporting_years()[:100], "year": year, "stats": stats, "page_obj": page,
        "club_history": colony_history.club_history(timezone.localdate(), members=members),
        "club_history_scoped": not (manage is None if overdue else read is None or manage is None),
        "year_form": form if manage is None else None, "missing": missing, "filter_query": query.urlencode(),
        "today": timezone.localdate(), "overdue": overdue, "can_manage_reports": manage is None or bool(manage),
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
    locked = campaign.reports.exists()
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
        "target": f"Meldejahr {year}", "notes": [{"label": "Grund", "value": event.reason}],
        "changes": snapshot_changes(event.before, event.after, colonies.YEAR_FIELDS),
    } for event in events]
    return render(request, "members/colony_year_edit.html", {
        "year": campaign, "form": form, "entries": entries, "audit_page": page,
    }, status=400 if request.method == "POST" else 200)


def _report_page(request, member, *, administrator, editable):
    if request.method == "POST" and not request.GET.get("jahr"):
        raise PermissionDenied
    try:
        year = _selected_year(request, own_member=member if not administrator and editable else None)
    except ValidationError as error:
        return render(request, "members/colony_report.html", {"error": error.messages[0]}, status=400)
    report = colonies.report_for(member, year) if year else None
    current = report.current_revision if report else None
    today = timezone.localdate()
    member_at_reference = bool(year and colonies.membership_at_reference(member, year, administrator=administrator))
    eligible = member_at_reference and colonies.reporting_dates_allow(year, today, administrator=administrator)
    allowed = editable and eligible
    reporting_rule = (
        colonies.required_at(type(member).objects.filter(pk=member.pk), year.reference_date)
        .values_list("report_required", flat=True).get() if year else None
    )
    if request.method == "POST" and not allowed:
        raise PermissionDenied
    form = ReportForm(request.POST if request.method == "POST" else None, initial={
        "expected": current.pk if current else 0, "count": current.count if current else None,
    })
    if request.method == "POST" and form.is_valid():
        try:
            colonies.record(request, year=year.pk, member_id=member.pk if administrator else None,
                            **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Völkermeldung gespeichert.")
            route = reverse("member_admin:colony_member", args=[member.pk]) if administrator else reverse("accounts:colonies")
            return redirect(route + f"?jahr={year.pk}")
    history = report.revisions.select_related("author").order_by("-number") if report else []
    page = Paginator(history, 25).get_page(request.GET.get("page"))
    entries = list(page.object_list)
    page.object_list = entries
    labels = audit_history.actor_labels(
        request, {item.author_id: item.author for item in entries}, reveal_account=editable,
    ) if administrator else {}
    for item in entries:
        item.author_label = labels.get(item.author_id, "Du" if item.author_id == request.user.pk else "Mitgliederverwaltung")
    return render(request, "members/colony_report.html", {
        "member": member, "administrator": administrator, "years": colonies.reporting_years()[:100],
        "year": year, "current": current, "report_form": form if allowed else None,
        "reporting_rule": reporting_rule, "member_at_reference": member_at_reference,
        "editable": editable, "today": today,
        "page_obj": page, "filter_query": f"jahr={year.pk}" if year else "",
    }, status=400 if request.method == "POST" else 200)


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
    return _report_page(request, member, administrator=True, editable=editable)
