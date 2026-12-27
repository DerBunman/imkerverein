from uuid import uuid4

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse, HttpResponseNotFound
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_variables
from django.views.decorators.http import require_http_methods

from accounts import mfa, role_admin
from members import colonies, member_admin
from notifications import mail

from . import (
    access,
    audit_history,
    batches,
    ical,
    manual_delivery,
    personal_feed,
    selectors,
    series,
    services,
)
from .forms import (
    CapacityForm,
    EventCreateForm,
    GuestForm,
    ManualNoticeCorrectionForm,
    ManualNoticeForm,
    MemberRegistrationForm,
    ReminderForm,
    SeriesChangeForm,
    SeriesCreateForm,
    SeriesScopeForm,
)
from .models import Event


@never_cache
@require_http_methods(["GET"])
def public_calendar(request):
    if not role_admin.operations_enabled():
        raise PermissionDenied
    search = request.GET.get("q", "").strip()[:120]
    rows = Event.objects.filter(published=True, audience="public")
    if search:
        rows = rows.filter(title__icontains=search)
    page = Paginator(rows.order_by("starts_at", "pk"), 20).get_page(request.GET.get("page"))
    return render(request, "events/public_calendar.html", {"page": page, "search": search})


@never_cache
@require_http_methods(["GET"])
def public_detail(request, event_id):
    if not role_admin.operations_enabled():
        raise PermissionDenied
    event = get_object_or_404(Event.objects.filter(published=True, audience="public"), pk=event_id)
    return render(request, "events/public_detail.html", {"event": event})


@never_cache
@require_http_methods(["GET"])
def public_feed(request):
    if not role_admin.operations_enabled():
        raise PermissionDenied
    rows = list(Event.objects.filter(published=True, audience="public").order_by(
        "starts_at", "pk",
    )[:ical.MAX_EVENTS + 1])
    if len(rows) > ical.MAX_EVENTS:
        return HttpResponse("Zu viele Termine für den Kalenderfeed.", status=503, content_type="text/plain")
    return HttpResponse(ical.render(rows), content_type="text/calendar; charset=utf-8")


@sensitive_variables("token")
@never_cache
@require_http_methods(["GET"])
def private_feed(request, token):
    rows = personal_feed.projection(token)
    if rows is None:
        response = HttpResponseNotFound("Kalender nicht verfügbar.", content_type="text/plain")
    elif len(rows) > ical.MAX_EVENTS:
        response = HttpResponse("Zu viele Termine für den Kalenderfeed.", status=503, content_type="text/plain")
    else:
        response = HttpResponse(ical.render(rows), content_type="text/calendar; charset=utf-8")
    response["Referrer-Policy"] = "no-referrer"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@sensitive_variables()
@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def feed_settings(request):
    user = access.actor(request)
    member = access.current_member(user) if user else None
    if not user or not mfa.verified_for(request, user) or not personal_feed._eligible(member, user):
        raise PermissionDenied
    url = ""
    error = ""
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "issue":
            # Validate the configured canonical origin before replacing an existing capability.
            mail.canonical_link(reverse("private_event_feed", args=["a" * 43]))
            from uuid import UUID

            try:
                token = personal_feed.issue(request, operation_id=UUID(request.POST.get("operation_id", "")))
            except (ValidationError, ValueError):
                error = "Die Ausstellung wurde bereits verarbeitet oder ist ungültig. Bitte neu laden."
            else:
                url = mail.canonical_link(reverse("private_event_feed", args=[token]))
        elif action == "revoke":
            personal_feed.revoke(request)
            messages.success(request, "Das persönliche Kalenderabo ist widerrufen.")
        else:
            raise PermissionDenied
    response = render(request, "events/feed_settings.html", {
        "feed_url": url, "feed_error": error, "operation_id": uuid4(),
    }, status=400 if error else 200)
    if url:
        response["Referrer-Policy"] = "no-referrer"
    return response


@never_cache
@require_http_methods(["GET"])
def calendar(request):
    rows = selectors.visible_events(request)
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    user = access.actor(request)
    member = access.current_member(user) if user else None
    can_manage_feed = bool(user and mfa.verified_for(request, user) and personal_feed._eligible(member, user))
    return render(request, "events/calendar.html", {
        "page": page, "can_create": manual_delivery.scope_set(request)["events.manage"] is None,
        "can_manage_feed": can_manage_feed,
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def create(request):
    if not manual_delivery.can_list(request):
        raise PermissionDenied
    form = EventCreateForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            event = services.create_event(request, **{
                key: form.cleaned_data[key] for key in (
                    "title", "starts_at", "ends_at", "audience", "capacity",
                    "reminder_enabled", "reminder_hours",
                )
            })
        except ValidationError as error:
            form.add_error(None, error)
        else:
            return redirect("events:detail", event_id=event.pk)
    return render(request, "events/create.html", {"form": form},
                  status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def create_series(request):
    if not manual_delivery.can_list(request):
        raise PermissionDenied
    form = SeriesCreateForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            group = series.create_recurring(
                request, title=data["title"], start_date=data["date"], start_time=data["start"],
                end_time=data["end"], audience=data["audience"], capacity=data["capacity"],
                frequency=data["frequency"], count=data["count"], until=data["until"],
                start_occurrence=data["start_occurrence"] or None,
                end_occurrence=data["end_occurrence"] or None,
                reminder_enabled=data["reminder_enabled"], reminder_hours=data["reminder_hours"],
            )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Terminserie als Entwurf angelegt.")
            return redirect("events:series_detail", event_id=group.occurrences.order_by("series_position").first().pk)
    return render(request, "events/series_create.html", {"form": form},
                  status=400 if request.method == "POST" else 200)


def _series_edit_revision(request, event):
    try:
        return series.series_audit_revision(request, event.series_id, event_id=event.pk)
    except PermissionDenied:
        if request.method == "POST":
            raise
        return None


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def series_detail(request, event_id):
    event, _, manager = selectors.event_detail(request, event_id)
    if not manager or not event.series_id:
        raise PermissionDenied
    revision = _series_edit_revision(request, event)
    action = request.POST.get("action") if request.method == "POST" else None
    change_form = SeriesChangeForm(
        request.POST if action == "change" else None,
        initial={"title": event.title, "day_shift": 0, "expected_audit": revision or 0},
    )
    scope_form = SeriesScopeForm(
        request.POST if action in {"publish", "cancel"} else None,
        initial={"expected_audit": revision or 0}, auto_id="series_action_%s",
    )
    if request.method == "POST":
        form = change_form if action == "change" else scope_form
        if action not in {"change", "publish", "cancel"}:
            raise PermissionDenied
        if form.is_valid():
            values = form.cleaned_data.copy()
            values.pop("confirm")
            try:
                if action == "change":
                    values["audience"] = values["audience"] or None
                    values["start_occurrence"] = values["start_occurrence"] or None
                    values["end_occurrence"] = values["end_occurrence"] or None
                    series.change(request, event.pk, **values)
                elif action == "publish":
                    series.publish(request, event.pk, **values)
                else:
                    series.cancel(request, event.pk, **values)
            except ValidationError as error:
                form.add_error(None, error)
            else:
                messages.success(request, {
                    "change": "Die ausgewählten Termine wurden geändert.",
                    "publish": "Die ausgewählten Termine wurden veröffentlicht.",
                    "cancel": "Die ausgewählten Termine wurden abgesagt.",
                }[action])
                return redirect("events:series_detail", event_id=event.pk)
    audit_page, audit = audit_history.paginated_audit(
        request, selectors.event_audit_queryset(request, series_id=event.series_id),
    )
    audit_query = request.GET.copy()
    audit_query.pop("audit_page", None)
    return render(request, "events/series_detail.html", {
        "event": event, "change_form": change_form, "scope_form": scope_form,
        "can_edit_series": revision is not None,
        "audit": audit, "audit_page": audit_page, "audit_query": audit_query.urlencode(),
    }, status=400 if request.method == "POST" else 200)


def _submit_simple_event_action(request, event, action):
    if action == "register":
        services.register_self(request, event.pk)
    elif action == "cancel_registration":
        services.cancel_self(request, event.pk)
    else:
        services.publish_event(request, event.pk)


def _submit_cancel_event(request, event):
    if request.POST.get("confirm") != "yes":
        raise ValidationError("Bitte die Terminabsage ausdrücklich bestätigen.")
    services.cancel_event(request, event.pk)


def _submit_member_registration(request, event):
    member_form = MemberRegistrationForm(request.POST)
    if not member_form.is_valid():
        raise ValidationError("Bitte eine gültige Person auswählen.")
    target = member_admin.visible(request).filter(
        pk=member_form.cleaned_data["member"],
    ).first()
    if target is None:
        raise PermissionDenied
    if not (
        member_admin.allowed(request, target, member_admin.READ)
        or member_admin.allowed(request, target, member_admin.MANAGE)
    ):
        raise PermissionDenied
    services.confirm_member(
        request, event.pk, target.pk,
        allow_overbooking=member_form.cleaned_data["allow_overbooking"],
    )


def _submit_member_removal(request, event):
    if request.POST.get("confirm") != "yes":
        raise ValidationError("Bitte die Abmeldung ausdrücklich bestätigen.")
    member_form = MemberRegistrationForm(request.POST)
    if not member_form.is_valid():
        raise ValidationError("Bitte eine gültige Person auswählen.")
    services.cancel_member(request, event.pk, member_form.cleaned_data["member"])


def _submit_guest_removal(request, event):
    if request.POST.get("confirm") != "yes":
        raise ValidationError("Bitte die Abmeldung ausdrücklich bestätigen.")
    from uuid import UUID

    try:
        guest_id = UUID(request.POST.get("guest", ""))
    except ValueError as error:
        raise ValidationError("Ungültige Gastkennung.") from error
    services.cancel_guest(request, event.pk, guest_id)


def _submit_participant_action(request, event, action, guest_form):
    if action == "guest":
        if not guest_form.is_valid():
            raise ValidationError("Bitte die Gastangaben prüfen.")
        services.confirm_guest(request, event.pk, **guest_form.cleaned_data)
    elif action == "member":
        _submit_member_registration(request, event)
    elif action == "remove_member":
        _submit_member_removal(request, event)
    else:
        _submit_guest_removal(request, event)


def _submit_reminder_action(request, event, manager, reminder_form):
    if not manager:
        raise PermissionDenied
    if not reminder_form.is_valid():
        raise ValidationError("Bitte die Erinnerungsangaben prüfen.")
    services.set_reminder(
        request, event.pk,
        enabled=reminder_form.cleaned_data["reminder_enabled"],
        hours=reminder_form.cleaned_data["reminder_hours"],
    )


def _submit_capacity_action(request, event):
    capacity_form = CapacityForm(request.POST)
    if not capacity_form.is_valid():
        raise ValidationError("Bitte eine gültige Kapazität angeben.")
    services.set_capacity(request, event.pk, capacity_form.cleaned_data["capacity"])


def _submit_detail_action(request, event, manager, guest_form, reminder_form):
    action = request.POST.get("action")
    if action in {"register", "cancel_registration", "publish"}:
        _submit_simple_event_action(request, event, action)
    elif action == "cancel_event":
        _submit_cancel_event(request, event)
    elif action in {"guest", "member", "remove_member", "remove_guest"}:
        _submit_participant_action(request, event, action, guest_form)
    elif action == "reminder":
        _submit_reminder_action(request, event, manager, reminder_form)
    elif action == "capacity":
        _submit_capacity_action(request, event)
    else:
        raise PermissionDenied


def _detail_member_candidates(request, manager):
    search = request.GET.get("q", "").strip()[:120]
    candidates = []
    if manager and request.method == "GET" and len(search) >= 2 and member_admin.can_list(request):
        candidates = colonies._members_at(
            member_admin.visible(request), timezone.localdate(),
        ).filter(
            Q(given_names__icontains=search) | Q(family_name__icontains=search)
            | Q(organization_name__icontains=search),
        ).order_by("family_name", "given_names", "pk")[:20]
    return search, candidates


def _detail_managed_pages(request, event, manager):
    if not manager:
        return None, None
    managed_members = Paginator(event.registrations.filter(
        state__in=("confirmed", "waiting"),
    ).select_related("member").order_by("created_at", "pk"), 20).get_page(
        request.GET.get("members_page"),
    )
    managed_guests = Paginator(
        event.guests.filter(state="confirmed").order_by("created_at", "pk"), 20,
    ).get_page(request.GET.get("guests_page"))
    return managed_members, managed_guests


def _detail_audit_context(request, event, manager):
    if not manager:
        return None, [], ""
    audit_page, audit = audit_history.paginated_audit(
        request, selectors.event_audit_queryset(request, event=event),
    )
    query = request.GET.copy()
    query.pop("audit_page", None)
    return audit_page, audit, query.urlencode()


def _detail_forms(request, event):
    form = GuestForm(
        request.POST if request.method == "POST" else None,
        initial={"guest_id": uuid4()},
    )
    reminder_form = ReminderForm(
        request.POST if request.method == "POST" and request.POST.get("action") == "reminder" else None,
        initial={"reminder_enabled": event.reminder_enabled, "reminder_hours": event.reminder_hours},
    )
    return form, reminder_form


def _detail_visible_state(request, event, member):
    participants = selectors.participant_projection(request, event.pk) if event.published else None
    own = event.registrations.filter(member=member).first() if member else None
    return participants, own


def _detail_can_search_members(request, manager):
    return manager and member_admin.can_list(request)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def detail(request, event_id):
    event, member, manager = selectors.event_detail(request, event_id)
    form, reminder_form = _detail_forms(request, event)
    if request.method == "POST":
        try:
            _submit_detail_action(request, event, manager, form, reminder_form)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            return redirect("events:detail", event_id=event.pk)
    participants, own = _detail_visible_state(request, event, member)
    search, candidates = _detail_member_candidates(request, manager)
    managed_members, managed_guests = _detail_managed_pages(request, event, manager)
    member_query = request.GET.copy()
    guest_query = request.GET.copy()
    member_query.pop("members_page", None)
    guest_query.pop("guests_page", None)
    audit_page, audit, audit_query = _detail_audit_context(request, event, manager)
    calendar_access = access.can_calendar(request)
    can_search_members = _detail_can_search_members(request, manager)
    return render(request, "events/detail.html", {
        "event": event, "member": member, "manager": manager, "participants": participants,
        "own": own, "guest_form": form, "reminder_form": reminder_form,
        "calendar_access": calendar_access,
        "member_search": search, "member_candidates": candidates,
        "can_search_members": can_search_members,
        "managed_members": managed_members, "managed_guests": managed_guests,
        "member_query": member_query.urlencode(), "guest_query": guest_query.urlencode(),
        "audit": audit, "audit_page": audit_page, "audit_query": audit_query,
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def manual_notices(request):
    if not manual_delivery.can_list(request):
        raise PermissionDenied
    form = ManualNoticeForm()
    correction_form = ManualNoticeCorrectionForm()
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "process_batch":
            try:
                result = batches.process_authorized(request, request.POST.get("batch", ""))
            except ValidationError as error:
                messages.error(request, "; ".join(error.messages))
            else:
                processed, deferred = result["processed"], result["deferred"]
                if deferred:
                    messages.warning(request, (
                        f"{processed} Benachrichtigungen verarbeitet, {deferred} zurückgestellt. "
                        "Bitte nach Freigabe der Mailwarteschlange erneut verarbeiten."
                    ))
                elif processed:
                    messages.success(request, f"{processed} Benachrichtigungen verarbeitet.")
                else:
                    messages.info(request, "Keine offenen Sammelzustellungen zu verarbeiten.")
            return redirect("events:manual_notices")
        if action == "correct":
            correction_form = ManualNoticeCorrectionForm(request.POST)
            if correction_form.is_valid():
                try:
                    services.correct_manual_notice(
                        request, request.POST.get("notice", ""),
                        services.ManualNoticeCorrection(**correction_form.cleaned_data),
                    )
                except (ValidationError, ValueError) as error:
                    correction_form.add_error(None, error)
                else:
                    messages.success(request, "Der Zustellnachweis wurde korrigiert.")
                    return redirect("events:manual_notices")
        else:
            form = ManualNoticeForm(request.POST)
            if form.is_valid():
                try:
                    services.record_manual_notice(
                        request, request.POST.get("notice", ""), **form.cleaned_data,
                    )
                except (ValidationError, ValueError) as error:
                    form.add_error(None, error)
                else:
                    return redirect("events:manual_notices")
    rows = manual_delivery.visible(request).select_related(
        "event", "registration__member", "guest",
    ).order_by("created_at", "pk")
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    documented_rows = manual_delivery.documented(request).select_related(
        "event", "registration__member", "guest", "delivered_by",
    ).order_by("-delivered_at", "-pk")
    documented_page = Paginator(documented_rows, 20).get_page(request.GET.get("done_page"))
    documented_notices = list(documented_page)
    labels = audit_history.actor_labels_for_notices(request, documented_notices)
    for notice in documented_notices:
        notice.actor_label = labels.get(notice.delivered_by_id, f"Konto #{notice.delivered_by_id}")
        notice.method_label = audit_history.method_label(notice.method)
        notice.min_occurred_on = timezone.localtime(notice.occasion_at or notice.created_at).date()
    open_batches = list(batches.open_batches(request)[:51])
    done_query = request.GET.copy()
    done_query.pop("done_page", None)
    return render(request, "events/manual_notices.html", {
        "page": page, "form": form, "correction_form": correction_form,
        "documented_page": documented_page, "documented_query": done_query.urlencode(),
        "today": timezone.localdate(),
        "open_batches": open_batches[:50],
        "open_batches_truncated": len(open_batches) > 50,
        "batch_item_count": batches.pending_count(request),
    }, status=400 if request.method == "POST" else 200)
