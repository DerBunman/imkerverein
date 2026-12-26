from django.urls import path

from fees import batch_views

from . import colony_views, member_admin_views, member_export_views, profile_request_views

app_name = "member_admin"
urlpatterns = [
    path("", member_admin_views.index, name="index"),
    path("aufnehmen/", member_admin_views.manual_admission, name="manual_admission"),
    path("export/", member_export_views.index, name="export"),
    path("voelker/", colony_views.index, name="colony_index"),
    path("voelker/abrechnung/", batch_views.index, name="colony_batch"),
    path("voelker/abrechnung/<int:year>/", batch_views.index, name="colony_batch_year"),
    path("voelker/<int:year>/bearbeiten/", colony_views.year_edit, name="colony_year_edit"),
    path("<uuid:key>/voelker/", colony_views.member_report, name="colony_member"),
    path("aenderungswuensche/", profile_request_views.index, name="profile_requests"),
    path("aenderungswuensche/<int:key>/", profile_request_views.decide, name="profile_request_decide"),
    path("einladungen/", member_admin_views.invite_selected, name="invite_selected"),
    path("<uuid:key>/", member_admin_views.detail, name="detail"),
    path("<uuid:key>/historie/archiv/", member_admin_views.history_archive, name="history_archive"),
    path("<uuid:key>/eintritt/", member_admin_views.first_entry, name="first_entry"),
    path("<uuid:key>/personenart/", member_admin_views.person_classification, name="person_classification"),
    path("<uuid:key>/kontozugang/", member_admin_views.account_access, name="account_access"),
    path("<uuid:key>/rechte-ruhen/", member_admin_views.rights_suspension, name="rights_suspension"),
    path("<uuid:key>/rechte/", member_admin_views.rights, name="rights"),
    path("<uuid:key>/einladung/", member_admin_views.invite, name="invite"),
    path("<uuid:key>/lebenszyklus/", member_admin_views.lifecycle_change, name="lifecycle"),
]
