from django.contrib.auth.views import PasswordResetCompleteView, PasswordResetDoneView
from django.urls import path

from .views import (
    ClubLoginView,
    ClubLogoutView,
    ClubPasswordResetConfirmView,
    ClubPasswordResetView,
    home,
)

app_name = "accounts"
urlpatterns = [
    path("", home, name="home"),
    path("anmelden/", ClubLoginView.as_view(), name="login"),
    path("abmelden/", ClubLogoutView.as_view(), name="logout"),
    path("passwort-vergessen/", ClubPasswordResetView.as_view(), name="password_reset"),
    path(
        "passwort-vergessen/gesendet/",
        PasswordResetDoneView.as_view(template_name="accounts/password_reset_done.html"),
        name="password_reset_done",
    ),
    path(
        "passwort-zuruecksetzen/<uidb64>/<token>/",
        ClubPasswordResetConfirmView.as_view(), name="password_reset_confirm",
    ),
    path(
        "passwort-geaendert/",
        PasswordResetCompleteView.as_view(template_name="accounts/password_reset_complete.html"),
        name="password_reset_complete",
    ),
]
