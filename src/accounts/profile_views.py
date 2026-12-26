from datetime import date

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from members import member_admin, profile, profile_requests, reentry_history

from . import mfa


class OwnContactForm(forms.Form):
    expected = forms.CharField(max_length=64, widget=forms.HiddenInput)
    street = forms.CharField(label="Straße und Hausnummer", max_length=200, required=False)
    postal_code = forms.CharField(label="Postleitzahl", max_length=20, required=False)
    locality = forms.CharField(label="Ort", max_length=160, required=False)
    phone = forms.CharField(label="Telefon", max_length=80, required=False)
    mobile = forms.CharField(label="Mobiltelefon", max_length=80, required=False)


class ChangeRequestForm(forms.Form):
    expected = forms.CharField(
        max_length=64, widget=forms.HiddenInput(attrs={"id": "id_change_expected"}),
    )
    field = forms.ChoiceField(label="Feld")
    new_value = forms.CharField(label="Gewünschter Wert", max_length=150, required=False,
                               help_text="Geburtsdatum als JJJJ-MM-TT; leer nur für optionale Angaben.")
    reason = forms.CharField(label="Begründung", max_length=300, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, member, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["field"].choices = profile_requests.allowed_fields(member)


def _request_form(member, data=None):
    return ChangeRequestForm(member, data, initial={"expected": member_admin.revision(member)})


def _form(member, data=None):
    return OwnContactForm(data, initial={
        "expected": member_admin.revision(member),
        **{key: getattr(member, key) for key in profile.CONTACT_FIELDS},
    })


def _render(request, user, projection, *, form=None, request_form=None, status=200):
    if form is None and projection.get("can_edit"):
        form = _form(projection["member"])
    member = projection.get("member")
    if member and projection.get("can_edit") and profile_requests.allowed_fields(member) and request_form is None:
        request_form = _request_form(member)
    today = timezone.localdate()
    history = reentry_history.reentry_history(member, today) if member else None
    first_entry_day = None
    if member and member.first_entry_date:
        first_entry_day = member.first_entry_date
    elif member and member.first_entry_year:
        first_entry_day = date(member.first_entry_year, 12, 31)
    first_entry_hidden = bool(
        history and (
            not history["visible"]
            or (
                first_entry_day is not None
                and reentry_history.date_hidden(
                    member, first_entry_day, today, rejoins=reentry_history.rejoin_dates(member),
                )
            )
        )
    )
    return render(request, "accounts/profile.html", {
        "account": user, **projection, "contact_form": form, "request_form": request_form,
        "change_requests": profile_requests.own_history(member, user) if member else [],
        "reentry_history": history,
        "first_entry_hidden": first_entry_hidden,
    }, status=status)


def page(request, user):
    return _render(request, user, profile.projection(request, user))


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_POST
def contact(request):
    user = mfa.current_account(request)
    if user is None:
        raise PermissionDenied
    member = profile.editable_member(request, user)
    form = _form(member, request.POST)
    if form.is_valid():
        try:
            profile.update_contact(request, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Kontaktdaten gespeichert.")
            return redirect("accounts:profile")
    projection = profile.projection(request, user)
    if not projection.get("can_edit"):
        raise PermissionDenied
    return _render(request, user, projection, form=form, status=400)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_POST
def change_request(request):
    user = mfa.current_account(request)
    member = profile.editable_member(request, user)
    form = _request_form(member, request.POST)
    if form.is_valid():
        try:
            profile_requests.submit(request, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Änderungswunsch eingereicht.")
            return redirect("accounts:profile")
    projection = profile.projection(request, user)
    if not projection.get("can_edit"):
        raise PermissionDenied
    return _render(request, user, projection, request_form=form, status=400)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_POST
def withdraw_request(request, key):
    try:
        profile_requests.withdraw(request, key)
    except ValidationError as error:
        messages.error(request, error.messages[0])
    else:
        messages.success(request, "Änderungswunsch zurückgezogen.")
    return redirect("accounts:profile")
