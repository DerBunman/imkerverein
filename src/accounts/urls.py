from django.contrib.auth.views import PasswordResetCompleteView, PasswordResetDoneView
from django.urls import path

from fees import account_views
from members import colony_views, member_directory_views, public_profile_views
from notifications import views as notification_views
from website import search_views

from . import email_change_views, invitation_views, mfa_views, profile_views, role_admin_views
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
    path("mitglieder/", member_directory_views.index, name="member_directory"),
    path("profil/", home, {"section": "profile"}, name="profile"),
    path("profil/oeffentlich/", public_profile_views.settings, name="public_profile"),
    path("profil/oeffentlich/widerrufen/", public_profile_views.withdraw, name="public_profile_withdraw"),
    path("profil/oeffentlich/bild/", public_profile_views.own_image, name="public_profile_image"),
    path("voelker/", colony_views.own, name="colonies"),
    path("beitraege/", account_views.index, name="fees_own"),
    path("beitraege/<int:year>/", account_views.detail, name="fees_own_detail"),
    path("beitraege/<int:year>/pdf/", account_views.pdf, name="fees_own_pdf"),
    path("profil/kontakt/", profile_views.contact, name="profile_contact"),
    path("profil/aenderungswunsch/", profile_views.change_request, name="profile_change_request"),
    path("profil/aenderungswunsch/<int:key>/zurueckziehen/", profile_views.withdraw_request,
         name="profile_request_withdraw"),
    path("sicherheit/", home, {"section": "security"}, name="security"),
    path("benachrichtigungen/", notification_views.preferences_page, name="notifications"),
    path("benachrichtigungen/zentrale/", notification_views.center_page, name="notification_center"),
    path("suche/", search_views.search, name="search"),
    path("anmelden/", ClubLoginView.as_view(), name="login"),
    path("abmelden/", ClubLogoutView.as_view(), name="logout"),
    path("rollen/", role_admin_views.overview, name="role_admin"),
    path("rollen/konto/<int:user_id>/", role_admin_views.account_rights, name="role_account"),
    path("rollen/neu/", role_admin_views.role_edit, name="role_create"),
    path("rollen/grundrolle/", role_admin_views.base_role_edit, name="role_base"),
    path("rollen/<int:role_id>/bearbeiten/", role_admin_views.role_edit, name="role_edit"),
    path("rollen/<int:role_id>/archivieren/", role_admin_views.role_archive, name="role_archive"),
    path("rollen/zuweisen/", role_admin_views.grant_create, name="role_grant"),
    path("rollen/entziehen/<str:kind>/<int:grant_id>/", role_admin_views.grant_revoke, name="role_revoke"),
    path("rollen/delegieren/", role_admin_views.authority_edit, name="role_authority"),
    path("rollen/delegation-entziehen/<int:user_id>/", role_admin_views.authority_revoke, name="role_authority_revoke"),
    path("einladung/link/<str:token>/", invitation_views.open_link, name="invitation_link"),
    path("einladung/annehmen/", invitation_views.accept, name="invitation_accept"),
    path("einladung/konto-wechseln/", invitation_views.switch_account, name="invitation_switch"),
    path("einladung/abgeschlossen/", invitation_views.complete, name="invitation_complete"),
    path("email-aendern/", email_change_views.start, name="email_change"),
    path("email-aendern/link/<str:token>/", email_change_views.open_link, name="email_change_link"),
    path("email-aendern/bestaetigen/", email_change_views.confirm, name="email_change_confirm"),
    path("email-aendern/fertig/", email_change_views.complete, name="email_change_complete"),
    path("mfa/pruefen/", mfa_views.challenge, name="mfa_challenge"),
    path("mfa/einrichten/", mfa_views.setup, name="mfa_setup"),
    path("mfa/bestaetigen/", mfa_views.confirm, name="mfa_confirm"),
    path("mfa/sitzungen-widerrufen/", mfa_views.revoke_sessions, name="mfa_revoke_sessions"),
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
