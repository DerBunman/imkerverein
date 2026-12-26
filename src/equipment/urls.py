from django.urls import path

from . import views

app_name = "equipment"
urlpatterns = [
    path("", views.catalog, name="catalog"),
    path("aenderungen/", views.inventory_changes, name="inventory_changes"),
    path("ausleihen/", views.my_loans, name="my_loans"),
    path("ausleihen/<uuid:loan_id>/", views.member_loan_detail, name="member_loan_detail"),
    path("weiterverleihungen/", views.my_transfers, name="my_transfers"),
    path("reservierungen/", views.my_reservations, name="my_reservations"),
    path("reservierung/<uuid:reservation_id>/", views.reservation_detail, name="reservation_detail"),
    path("<uuid:asset_id>/", views.asset_detail, name="asset_detail"),
]
