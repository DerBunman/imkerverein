from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from accounts import role_admin_views

from . import (
    applications,
    audit_history,
    colony_history,
    entry_history,
    entry_rules,
    lifecycle,
    member_account_filters,
    member_accounts,
    member_admin,
    member_invites,
    member_list,
    member_rights,
    protected_documents,
    reentry_history,
)
from .lifecycle_forms import ACTIONS, LifecycleForm
from .member_admin_forms import (
    ContactForm,
    DecisionForm,
    FirstEntryForm,
    ManualAdmissionForm,
    PersonClassificationForm,
)
from .models import MemberLifecycleEvent, MembershipApplication
from .selectors import membership_snapshot, membership_snapshots


@never_cache
@require_safe
def index(request):
    projection = member_admin.scopes_many(
        request, member_admin.READ, member_admin.MANAGE, member_admin.ACCOUNT_READ, member_admin.INVITE,
    )
    read, manage = projection[member_admin.READ], projection[member_admin.MANAGE]
    if read is not None and manage is not None and not (read or manage):
        raise PermissionDenied
    filters = member_list.filter_params(request.GET)
    account_filters = member_account_filters.params(request.GET)
    account_read = projection[member_admin.ACCOUNT_READ]
    day = timezone.localdate()
    members = member_admin.visible_from_scopes(read, manage).select_related("user")
    filtered = member_list.matching_members(
        members, filters["q"], kind=filters["kind"], status=filters["status"], day=day,
    )
    filtered = member_account_filters.apply(
        filtered, account_filters, account_read, day=day, now=timezone.now(),
    )
    page = Paginator(filtered, 25).get_page(request.GET.get("page"))
    rows = list(page.object_list)
    page.object_list = rows
    snapshots = membership_snapshots(rows, day)
    # Read-only projection for this list; detail and write endpoints recheck each object.
    invite = projection[member_admin.INVITE]
    for member in rows:
        member.snapshot = snapshots[member.pk]
        key = str(member.pk)
        member.can_read_account = account_read is None or key in account_read
        member.can_invite = (
            member.can_read_account
            and (invite is None or key in invite)
            and (read is None or manage is None or key in read or key in manage)
        )
    states = member_invites.list_states([member for member in rows if member.can_read_account], snapshots)
    for member in rows:
        member.account_state = states.get(member.pk)
    return render(request, "members/member_admin.html", {"page_obj": page, "query": filters["q"], "filters": filters,
                  "filter_query": member_list.query_string(filters),
                  "list_filter_query": member_list.query_string(filters | account_filters),
                  "account_filters": account_filters,
                  "account_filters_active": any(account_filters.values()),
                  "can_filter_accounts": account_read is None or bool(account_read),
                  "account_choices": member_account_filters.ACCOUNT_CHOICES,
                  "invitation_choices": member_account_filters.INVITATION_CHOICES,
                  "mail_choices": member_account_filters.MAIL_CHOICES,
                  "kind_choices": member_list.type_choices(), "status_choices": member_list.STATUS_CHOICES,
                  "can_select": any(row.can_invite and row.account_state["action"] for row in page.object_list),
                  "can_admit_manually": manage is None and applications.can_review(request),
                  "can_review_profile_requests": manage is None or bool(manage),
                  "missing_account_read": any(not row.can_read_account for row in page.object_list),
                  "missing_invite": any(not row.can_invite for row in page.object_list)})


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def manual_admission(request):
    if not member_admin.can_decide(request):
        raise PermissionDenied
    form = ManualAdmissionForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            member = member_admin.admit_manually(request, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Mitglied aufgenommen. Es wurde kein Onlinekonto angelegt.")
            return redirect("member_admin:detail", key=member.pk)
    return render(request, "members/manual_admission.html", {"form": form},
                  status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def detail(request, key):
    member = get_object_or_404(member_admin.visible(request).select_related("user"), pk=key)
    editable = member_admin.allowed(request, member, member_admin.MANAGE)
    if not editable and not member_admin.allowed(request, member, member_admin.READ):
        raise PermissionDenied
    if request.method == "POST" and not editable:
        raise PermissionDenied
    form = ContactForm(request.POST if request.method == "POST" else None, instance=member,
                       initial={"expected": member_admin.revision(member)})
    if request.method == "POST" and form.is_valid():
        try:
            member_admin.update_contact(request, key, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Stammdaten gespeichert.")
            return redirect("member_admin:detail", key=key)
    can_read_account = member_admin.allowed(request, member, member_admin.ACCOUNT_READ)
    today = timezone.localdate()
    reentry = reentry_history.reentry_history(member, today)
    rejoins = reentry_history.rejoin_dates(member)
    cutoff = reentry_history.expired_cutoff(member, today, rejoins=rejoins)

    def date_hidden(reference_day):
        return reference_day is not None and cutoff is not None and reference_day <= cutoff

    reentry_expired = bool(
        reentry and (reentry["has_hidden_periods"] or not reentry["visible"])
    )
    lifecycle_events_qs = member.lifecycle_events.select_related("actor").annotate(corrected=Exists(
        MemberLifecycleEvent.objects.filter(kind__in=lifecycle.CORRECTION_KINDS, related_event_id=OuterRef("pk")),
    )).order_by("-created_at", "-pk")
    types_qs = member.memberships.select_related(
        "membership_type", "recorded_by",
    ).order_by("-valid_from", "-pk")
    statuses_qs = member.status_periods.select_related("recorded_by").order_by("-valid_from", "-pk")
    hidden_lifecycle_ids = set()
    if cutoff is not None:
        lifecycle_events_qs = lifecycle_events_qs.filter(effective_date__gt=cutoff)
        types_qs = types_qs.exclude(valid_until__isnull=False, valid_until__lte=cutoff)
        statuses_qs = statuses_qs.exclude(valid_until__isnull=False, valid_until__lte=cutoff)
        hidden_lifecycle_ids = set(
            member.lifecycle_events.filter(effective_date__lte=cutoff).values_list("pk", flat=True)
        )
    lifecycle_events = list(lifecycle_events_qs[:20])
    types = list(types_qs[:50])
    statuses = list(statuses_qs[:50])
    audit_qs = member.changes.select_related("actor").order_by("-created_at", "-pk")
    if not can_read_account:
        audit_qs = audit_qs.exclude(action__in=("invitation", "login_reminder", "account_activation",
                                                "account_locked", "account_unlocked", "email_changed", "lifecycle_access_revoked"))
    if cutoff is not None:
        cutoff_iso = cutoff.isoformat()
        missing_date = ~Q(details__has_key="date")
        old_lifecycle = Q(action="lifecycle") & (
            Q(details__date__lte=cutoff_iso) | missing_date
        )
        old_admission = Q(action__in=("admission", "manual_admission", "import_create")) & (
            Q(details__date__lte=cutoff_iso) | missing_date
        )
        hidden_q = old_lifecycle | old_admission
        if hidden_lifecycle_ids:
            hidden_q |= Q(action="lifecycle_access_revoked", details__event__in=hidden_lifecycle_ids)
        audit_qs = audit_qs.exclude(hidden_q)
        audit_qs = audit_history.filter_historical_audit(audit_qs, cutoff)
    audit_page = Paginator(audit_qs, 20).get_page(request.GET.get("audit_page"))
    actors = {
        event.actor_id: event.actor for event in [*audit_page, *lifecycle_events]
    }
    actors.update({
        period.recorded_by_id: period.recorded_by for period in [*types, *statuses]
    })
    display_scopes = member_admin.detail_display_scopes(request)
    labels = audit_history.actor_labels(request, actors, reveal_account=editable, display_scopes=display_scopes)
    for event in lifecycle_events:
        event.audit_actor = labels[event.actor_id]
    for period in [*types, *statuses]:
        period.audit_actor = labels[period.recorded_by_id]
    lifecycle_ids = [event.details.get("event") for event in audit_page if event.action == "lifecycle"]
    lifecycle_by_id = {event.pk: event for event in member.lifecycle_events.filter(pk__in=lifecycle_ids).annotate(
        corrected=Exists(MemberLifecycleEvent.objects.filter(kind__in=lifecycle.CORRECTION_KINDS,
                                                             related_event_id=OuterRef("pk"))),
    )}
    return render(request, "members/member_detail.html", {
        "member": member, "form": form, "editable": editable,
        **personal_document_context(request, member),
        "colony_history": colony_history.annual_history(member, today),
        "can_classify_person": member_admin.can_classify(request, member),
        "rights": role_admin_views.rights_panel(request, member.user, member=member),
        "can_read_account": can_read_account,
        **member_admin.detail_action_flags(request, member, display_scopes=display_scopes),
        "account_control": member_accounts.panel(request, member),
        "account_state": member_invites.state(member) if can_read_account else None,
        "snapshot": membership_snapshot(member, today),
        "types": types, "statuses": statuses,
        "audit": audit_history.member_entries(member, audit_page, labels, editable=editable,
                                               account_read=can_read_account, lifecycle_by_id=lifecycle_by_id,
                                               date_hidden=date_hidden if cutoff is not None else None),
        "audit_page": audit_page, "lifecycle_events": lifecycle_events,
        "pending_resignation": lifecycle.correctable_resignation(member),
        "correctable_event": lifecycle.correctable_event(member),
        "rights_control": member_rights.panel(request, member),
        "reentry_history": reentry,
        "reentry_expired": reentry_expired,
        "can_view_history_archive": bool(editable and reentry_expired),
        "history_archive_url": reverse("member_admin:history_archive", kwargs={"key": member.pk})
        if editable and reentry_expired else "",
    }, status=400 if request.method == "POST" else 200)


@never_cache
@require_safe
def history_archive(request, key):
    """Privileged full membership history beyond the regular 10-year display rule."""
    member = get_object_or_404(member_admin.visible(request).select_related("user"), pk=key)
    if not member_admin.allowed(request, member, member_admin.MANAGE):
        raise PermissionDenied
    can_read_account = member_admin.allowed(request, member, member_admin.ACCOUNT_READ)
    audit = member.changes.select_related("actor").order_by("-created_at", "-pk")
    if not can_read_account:
        audit = audit.exclude(action__in=("invitation", "login_reminder", "account_activation",
                                          "account_locked", "account_unlocked", "email_changed", "lifecycle_access_revoked"))
    audit_page = Paginator(audit, 20).get_page(request.GET.get("audit_page"))
    lifecycle_events = list(member.lifecycle_events.select_related("actor").annotate(corrected=Exists(
        MemberLifecycleEvent.objects.filter(kind__in=lifecycle.CORRECTION_KINDS, related_event_id=OuterRef("pk")),
    )).order_by("-created_at", "-pk")[:50])
    types = list(member.memberships.select_related(
        "membership_type", "recorded_by",
    ).order_by("-valid_from", "-pk")[:50])
    statuses = list(member.status_periods.select_related("recorded_by").order_by("-valid_from", "-pk")[:50])
    actors = {event.actor_id: event.actor for event in [*audit_page, *lifecycle_events]}
    actors.update({period.recorded_by_id: period.recorded_by for period in [*types, *statuses]})
    display_scopes = member_admin.detail_display_scopes(request)
    labels = audit_history.actor_labels(request, actors, reveal_account=True, display_scopes=display_scopes)
    for event in lifecycle_events:
        event.audit_actor = labels[event.actor_id]
    for period in [*types, *statuses]:
        period.audit_actor = labels[period.recorded_by_id]
    lifecycle_ids = [event.details.get("event") for event in audit_page if event.action == "lifecycle"]
    lifecycle_by_id = {event.pk: event for event in member.lifecycle_events.filter(pk__in=lifecycle_ids).annotate(
        corrected=Exists(MemberLifecycleEvent.objects.filter(kind__in=lifecycle.CORRECTION_KINDS,
                                                             related_event_id=OuterRef("pk"))),
    )}
    return render(request, "members/member_history_archive.html", {
        "member": member, "types": types, "statuses": statuses,
        "lifecycle_events": lifecycle_events, "audit_page": audit_page,
        "audit": audit_history.member_entries(member, audit_page, labels, editable=True,
                                               account_read=can_read_account, lifecycle_by_id=lifecycle_by_id),
    })


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def decide(request, key):
    if not member_admin.can_decide(request):
        raise PermissionDenied
    application = get_object_or_404(MembershipApplication, pk=key, verified_at__isnull=False)
    if hasattr(application, "decision"):
        return redirect("member_application_admin:index")
    form = DecisionForm(request.POST if request.method == "POST" else None, application=application)
    if request.method == "POST" and form.is_valid():
        try:
            decision = member_admin.decide(request, key, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, decision.get_outcome_display())
            if decision.member_id:
                return redirect("member_admin:detail", key=decision.member_id)
            return redirect("member_application_admin:index")
    return render(request, "members/application_decision.html", {"application": application, "form": form},
                  status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_POST
def invite(request, key):
    try:
        member_invites.send(request, key, expected_action=request.POST.get("expected_action"))
    except ValidationError as error:
        messages.error(request, error.messages[0])
    else:
        messages.success(request, "Mailauftrag gespeichert. Versand erfolgt über die Warteschlange.")
    if request.POST.get("return_to") == "list":
        return redirect("member_admin:index")
    return redirect("member_admin:detail", key=key)


@never_cache
@csrf_protect
@require_POST
def invite_selected(request):
    try:
        count = member_invites.send_selected(request, request.POST.getlist("selected"),
                                             confirmed=request.POST.get("confirm") == "on")
    except ValidationError as error:
        messages.error(request, error.messages[0])
    else:
        messages.success(request, f"{count} persönliche Mailaufträge gespeichert.")
    return redirect("member_admin:index")

def _lifecycle_selection(request, member):
    selected = request.POST.get("kind") if request.method == "POST" else request.GET.get("vorgang", "type_change")
    today = timezone.localdate()
    snapshot = membership_snapshot(member, today)
    deceased = bool(snapshot["status"] and snapshot["status"].status == "deceased")
    if selected == "death_correct" or (request.method != "POST" and selected == "death" and deceased):
        selected = "death"
    death_correction = selected == "death" and deceased
    return today, snapshot, deceased, selected, death_correction


def _lifecycle_actions(member, selected, deceased):
    actions = [{"key": code, "label": "Todesfall korrigieren" if code == "death" and deceased else label,
                "description": description} for code, label, description in ACTIONS]
    resignation = lifecycle.correctable_resignation(member)
    if resignation or selected == "resign_correct":
        actions.append({"key": "resign_correct", "label": "Kündigungseintrag korrigieren",
                        "description": "Nur irrtümlich erfasste, noch nicht wirksame Kündigung korrigieren."})
    correction_event = lifecycle.correctable_event(member)
    if correction_event or selected == "event_correct":
        actions.append({"key": "event_correct", "label": "Letzten Vorgang korrigieren",
                        "description": "Fehlerhaften Eintrag mit Nachweis korrigieren."})
    current = next((action for action in actions if action["key"] == selected), None)
    return actions, resignation, correction_event, current


def _lifecycle_reactivation_event(death_event, death_correction, correction_event, selected):
    if death_correction:
        return death_event
    if (selected == "event_correct" and correction_event
            and correction_event.kind in {"resign", "exclude", "dissolve"}):
        return correction_event
    return None


def _lifecycle_correction_available(
    selected, *, death_correction, death_event, resignation, correction_event,
):
    if death_correction and not death_event:
        return False
    if selected == "resign_correct" and not resignation:
        return False
    return selected != "event_correct" or bool(correction_event)


def _lifecycle_form(request, member, page):
    if request.method != "POST" and (
        page["honorary"] or not _lifecycle_correction_available(
            page["selected"], death_correction=page["death_correction"], death_event=page["death_event"],
            resignation=page["resignation"], correction_event=page["correction_event"],
        )
    ):
        return None
    return LifecycleForm(
        request.POST if request.method == "POST" else None, can_reactivate=page["can_reactivate"],
        initial={"expected": lifecycle.revision(member),
                 "kind": "death_correct" if page["death_correction"] else page["selected"],
                 "effective_date": page["today"], "notice_date": page["today"]},
    )


def _lifecycle_submission(request, key, form, *, can_reactivate):
    if form is None or not form.is_valid():
        return None
    try:
        if request.POST.get("reactivate_account") and not can_reactivate:
            raise PermissionDenied
        event = lifecycle.apply(request, key, form.cleaned_data)
    except ValidationError as error:
        form.add_error(None, error)
        return None
    messages.success(request, f"{event.get_kind_display()} dokumentiert.")
    return redirect("member_admin:detail", key=key)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def lifecycle_change(request, key):
    member = get_object_or_404(member_admin.visible(request), pk=key)
    if not lifecycle.can_manage(request, member):
        raise PermissionDenied
    today, snapshot, deceased, selected, death_correction = _lifecycle_selection(request, member)
    death_event = lifecycle.correctable_death(member) if death_correction else None
    actions, resignation, correction_event, current = _lifecycle_actions(member, selected, deceased)
    honorary = request.method != "POST" and selected == "honorary"
    reactivation_event = _lifecycle_reactivation_event(
        death_event, death_correction, correction_event, selected,
    )
    can_reactivate = bool(reactivation_event and lifecycle.correction_account_allowed(request, member))
    page = {
        "selected": selected, "death_correction": death_correction, "death_event": death_event,
        "resignation": resignation, "correction_event": correction_event, "honorary": honorary,
        "can_reactivate": can_reactivate, "today": today,
    }
    form = _lifecycle_form(request, member, page)
    if request.method == "POST":
        response = _lifecycle_submission(request, key, form, can_reactivate=can_reactivate)
        if response is not None:
            return response
    return render(request, "members/lifecycle.html", {
        "member": member, "form": form, "actions": actions, "selected": selected,
        "current": current, "honorary": honorary, "snapshot": snapshot, "today": today,
        "death_correction": death_correction, "death_event": death_event,
        "resignation": resignation, "correction_event": correction_event,
        "rejoin_late_entry_warning": entry_rules.REJOIN_LATE_ENTRY_WARNING,
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_POST
@role_admin_views.explain_denial
def rights(request, key):
    role_admin_views.save_account_rights(request, member_key=key)
    return redirect(reverse("member_admin:detail", kwargs={"key": key}) + "#member-rights")


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_POST
@role_admin_views.explain_denial
def rights_suspension(request, key):
    try:
        suspended = member_rights.change(
            request, key, action=request.POST.get("action"), expected=request.POST.get("expected"),
            reason=request.POST.get("reason"), confirmed=request.POST.get("confirm") == "on",
        )
    except ValidationError as error:
        messages.error(request, error.messages[0])
    else:
        messages.success(
            request,
            "Mitgliedsrechte ruhen jetzt. Portalzugang, eigene Daten und Völkermeldung bleiben möglich."
            if suspended else "Ruhen der Mitgliedsrechte aufgehoben. Die Mitgliedsrechte sind wieder aktiv.",
        )
    return redirect(reverse("member_admin:detail", kwargs={"key": key}) + "#member-rights-status")


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_POST
@role_admin_views.explain_denial
def account_access(request, key):
    try:
        active = member_accounts.change(
            request, key, action=request.POST.get("action"), expected=request.POST.get("expected"),
            reason=request.POST.get("reason"), confirmed=request.POST.get("confirm") == "on",
        )
    except ValidationError as error:
        messages.error(request, error.messages[0])
    else:
        messages.success(request, "Konto entsperrt." if active else "Konto gesperrt. Bestehende Sitzungen sind ungültig.")
    return redirect(reverse("member_admin:detail", kwargs={"key": key}) + "#member-online-account")


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def person_classification(request, key):
    member = get_object_or_404(member_admin.visible(request), pk=key)
    if not member_admin.allowed(request, member, member_admin.MANAGE):
        raise PermissionDenied
    if request.method != "POST" and not member_admin.can_classify(request, member):
        return redirect("member_admin:detail", key=key)
    form = PersonClassificationForm(request.POST if request.method == "POST" else None,
                                    initial={"expected": member_admin.revision(member)})
    if request.method == "POST" and form.is_valid():
        try:
            member_admin.classify_person(request, key, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Personenart zugeordnet.")
            return redirect("member_admin:detail", key=key)
    return render(request, "members/person_classification.html", {"member": member, "form": form},
                  status=400 if request.method == "POST" else 200)


def personal_document_context(request, member):
    docs = protected_documents.member_documents(request, member)
    if docs is None:
        return {}
    page = Paginator(docs, 5).get_page(request.GET.get("documents_page"))
    query = request.GET.copy()
    query.pop("documents_page", None)
    return {
        "personal_documents_page": page,
        "personal_documents_query": query.urlencode(),
        "can_create_personal_document": protected_documents.can_create(request),
    }


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def first_entry(request, key):
    member = get_object_or_404(member_admin.visible(request), pk=key)
    if member.archived_at or not member_admin.allowed(request, member, member_admin.MANAGE):
        raise PermissionDenied
    periods = entry_history.initial_periods(member)
    can_adjust = entry_history.can_adjust(request, member)
    if request.method == "POST" and request.POST.get("adjust_periods") and not can_adjust:
        raise PermissionDenied
    form = FirstEntryForm(
        request.POST if request.method == "POST" else None, can_adjust=can_adjust,
        initial={"expected": entry_history.revision(member, periods),
                 "first_entry_date": member.first_entry_date,
                 "first_entry_year": member.first_entry_year if member.first_entry_date is None else None},
    )
    if request.method == "POST" and form.is_valid():
        try:
            entry_history.update(request, key, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Ersteintritt gespeichert.")
            return redirect(reverse("member_admin:detail", kwargs={"key": key}) + "#member-membership")
    return render(request, "members/first_entry.html", {
        "member": member, "form": form, "initial_membership": periods[0], "initial_status": periods[1],
    }, status=400 if request.method == "POST" else 200)
