from django.urls import path

from . import admin_views

app_name = "fulfillment_admin"
urlpatterns = [
    path("", admin_views.index, name="index"),
    path("lieferantenbestellungen/", admin_views.supplier_order_list, name="supplier_order_list"),
    path("lieferantenbestellungen/neu/", admin_views.supplier_order_create,
         name="supplier_order_create"),
    path("lieferantenbestellungen/<uuid:supplier_order_id>/", admin_views.supplier_order_detail,
         name="supplier_order_detail"),
    path("lieferantenbestellungen/<uuid:supplier_order_id>/export.csv",
         admin_views.supplier_order_export, name="supplier_order_export"),
    path("lieferantenbestellungen/<uuid:supplier_order_id>/druck/",
         admin_views.supplier_order_print, name="supplier_order_print"),
    path("abholmitteilungen/", admin_views.notice_list, name="notice_list"),
]
