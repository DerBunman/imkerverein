from django.urls import path

from . import views

app_name = "equipment_admin"
urlpatterns = [
    path("", views.admin_index, name="index"),
    path("typen/", views.type_list, name="type_list"),
    path("typen/anlegen/", views.type_create, name="type_create"),
    path("typen/<uuid:type_id>/", views.type_detail, name="type_detail"),
    path("geraete/", views.asset_list, name="asset_list"),
    path("geraete/anlegen/", views.asset_create, name="asset_create"),
    path("geraete/<uuid:asset_id>/", views.admin_asset_detail, name="asset_detail"),
    path("reservierungen/", views.reservation_list, name="reservation_list"),
    path("reservierungen/anlegen/", views.reservation_create, name="reservation_create"),
    path("reservierung/<uuid:reservation_id>/", views.admin_reservation_detail, name="reservation_detail"),
    path("ausleihen/", views.loan_list, name="loan_list"),
    path("ausleihen/ausgeben/", views.loan_create, name="loan_create"),
    path("ausleihen/<uuid:loan_id>/", views.admin_loan_detail, name="loan_detail"),
    path("mitteilungen/", views.notice_list, name="notice_list"),
    path("einstellungen/", views.reminder_settings, name="reminder_settings"),
    path("export/inventar.csv", views.inventory_export, name="inventory_export"),
    path("export/ausleihen.csv", views.loans_export, name="loan_export"),
    path("bestandsmeldungen/", views.inventory_communications, name="inventory_communications"),
]
