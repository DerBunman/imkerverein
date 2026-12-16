from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from members import member_admin, profile

from . import mfa


class OwnContactForm(forms.Form):
    expected = forms.CharField(max_length=64, widget=forms.HiddenInput)
    street = forms.CharField(label="Straße und Hausnummer", max_length=200, required=False)
    postal_code = forms.CharField(label="Postleitzahl", max_length=20, required=False)
    locality = forms.CharField(label="Ort", max_length=160, required=False)
    phone = forms.CharField(label="Telefon", max_length=80, required=False)
    mobile = forms.CharField(label="Mobiltelefon", max_length=80, required=False)


def _form(member, data=None):
    return OwnContactForm(data, initial={
        "expected": member_admin.revision(member),
        **{key: getattr(member, key) for key in profile.CONTACT_FIELDS},
    })


def _render(request, user, projection, *, form=None, status=200):
    if form is None and projection.get("can_edit"):
        form = _form(projection["member"])
    return render(request, "accounts/profile.html", {
        "account": user, **projection, "contact_form": form,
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
