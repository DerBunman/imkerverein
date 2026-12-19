from django import forms
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm
from django.core.exceptions import ValidationError
from django.db import transaction

from members.selectors import account_login_allowed
from notifications.quarantine import restore_quarantine_active


class EmailLoginForm(AuthenticationForm):
    username = forms.EmailField(
        label="E-Mail-Adresse",
        max_length=254,
        widget=forms.EmailInput(attrs={"autocomplete": "username", "autofocus": True}),
    )

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not account_login_allowed(user):
            raise ValidationError(self.error_messages["invalid_login"], code="invalid_login",
                                  params={"username": self.username_field.verbose_name})


class ClubPasswordResetForm(PasswordResetForm):
    email = forms.EmailField(
        label="E-Mail-Adresse",
        max_length=254,
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )

    def get_users(self, email):
        return (user for user in super().get_users(email) if account_login_allowed(user))

    @transaction.atomic
    def send_mail(self, *args, **kwargs):
        if not restore_quarantine_active(lock=True):
            return super().send_mail(*args, **kwargs)
