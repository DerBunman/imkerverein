from django.urls import path

from . import member_admin_views as views
from . import member_export_views

app_name = "member_admin"
urlpatterns = [
    path("", views.index, name="index"),
    path("aufnehmen/", views.manual_admission, name="manual_admission"),
    path("export/", member_export_views.index, name="export"),
    path("einladungen/", views.invite_selected, name="invite_selected"),
    path("<uuid:key>/", views.detail, name="detail"),
    path("<uuid:key>/personenart/", views.person_classification, name="person_classification"),
    path("<uuid:key>/kontozugang/", views.account_access, name="account_access"),
    path("<uuid:key>/rechte/", views.rights, name="rights"),
    path("<uuid:key>/einladung/", views.invite, name="invite"),
    path("<uuid:key>/lebenszyklus/", views.lifecycle_change, name="lifecycle"),
]
