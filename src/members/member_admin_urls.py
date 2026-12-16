from django.urls import path

from . import member_admin_views, member_export_views, office_admin_views

app_name = "member_admin"
urlpatterns = [
    path("", member_admin_views.index, name="index"),
    path("aufnehmen/", member_admin_views.manual_admission, name="manual_admission"),
    path("export/", member_export_views.index, name="export"),
    path("aemter/", office_admin_views.index, name="offices"),
    path("aemter/export/", office_admin_views.export, name="office_export"),
    path("aemter/<int:key>/", office_admin_views.change, name="office_change"),
    path("einladungen/", member_admin_views.invite_selected, name="invite_selected"),
    path("<uuid:key>/", member_admin_views.detail, name="detail"),
    path("<uuid:key>/personenart/", member_admin_views.person_classification, name="person_classification"),
    path("<uuid:key>/kontozugang/", member_admin_views.account_access, name="account_access"),
    path("<uuid:key>/rechte/", member_admin_views.rights, name="rights"),
    path("<uuid:key>/einladung/", member_admin_views.invite, name="invite"),
    path("<uuid:key>/lebenszyklus/", member_admin_views.lifecycle_change, name="lifecycle"),
]
