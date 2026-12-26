from django.urls import path

from . import views

app_name = "orders"
urlpatterns = [
    path("", views.campaign_list, name="index"),
    path("kampagne/<uuid:campaign_id>/", views.campaign_detail, name="campaign_detail"),
    path("meine/", views.my_orders, name="my_orders"),
    path("bestellung/<uuid:order_id>/", views.order_detail, name="order_detail"),
    path("bestellung/<uuid:order_id>/bearbeiten/", views.order_edit, name="order_edit"),
    path("bestellung/<uuid:order_id>/rechnung/", views.invoice, name="invoice"),
]
