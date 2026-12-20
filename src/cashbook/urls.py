from django.urls import path

from . import views

app_name = "cashbook"
urlpatterns = [
    path("", views.index, name="index"),
    path("konten/neu/", views.account_create, name="account_create"),
    path("konten/<uuid:account_id>/", views.account_detail, name="account_detail"),
    path("konten/<uuid:account_id>/bearbeiten/", views.account_edit, name="account_edit"),
    path("konten/<uuid:account_id>/beleg/neu/", views.entry_create, name="entry_create"),
    path("konten/<uuid:account_id>/beleg/<uuid:entry_id>/storno/", views.entry_reverse, name="entry_reverse"),
    path("konten/<uuid:account_id>/beleg/<uuid:entry_id>/korrektur/", views.entry_correct, name="entry_correct"),
    path("konten/<uuid:account_id>/abgleich/", views.reconcile, name="reconcile"),
    path("konten/<uuid:account_id>/abschluss/", views.period_close, name="period_close"),
    path("konten/<uuid:account_id>/wiedereroeffnen/", views.period_reopen, name="period_reopen"),
    path("umbuchung/neu/", views.transfer_create, name="transfer_create"),
    path("umbuchung/<uuid:transfer_id>/storno/", views.transfer_reverse, name="transfer_reverse"),
    path("jahresbericht/", views.annual_report, name="annual_report"),
]
