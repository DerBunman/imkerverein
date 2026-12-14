from django import forms
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm


class EmailLoginForm(AuthenticationForm):
    username = forms.EmailField(
        label="E-Mail-Adresse",
        max_length=254,
        widget=forms.EmailInput(attrs={"autocomplete": "username", "autofocus": True}),
    )


class ClubPasswordResetForm(PasswordResetForm):
    email = forms.EmailField(
        label="E-Mail-Adresse",
        max_length=254,
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )
