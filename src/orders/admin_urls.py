from django.urls import path

from . import admin_views

app_name = "orders_admin"
urlpatterns = [
    path("", admin_views.index, name="index"),
    path("katalog/<str:kind>/", admin_views.catalog_list, name="catalog_list"),
    path("katalog/<str:kind>/anlegen/", admin_views.catalog_create, name="catalog_create"),
    path("katalog/<str:kind>/<uuid:entity_id>/", admin_views.catalog_edit, name="catalog_edit"),
    path("kampagnen/", admin_views.campaign_list, name="campaign_list"),
    path("kampagnen/anlegen/", admin_views.campaign_create, name="campaign_create"),
    path("kampagnen/<uuid:campaign_id>/", admin_views.campaign_detail, name="campaign_detail"),
    path("kampagnen/<uuid:campaign_id>/bearbeiten/", admin_views.campaign_edit, name="campaign_edit"),
    path("kampagnen/<uuid:campaign_id>/endpreis-vorschau/", admin_views.campaign_finalization_preview,
         name="campaign_finalization_preview"),
    path("kampagnen/<uuid:campaign_id>/produkte/anlegen/", admin_views.campaign_product_create,
         name="campaign_product_create"),
    path("kampagnen/<uuid:campaign_id>/produkte/<uuid:row_id>/bearbeiten/",
         admin_views.campaign_product_edit, name="campaign_product_edit"),
    path("bestellungen/", admin_views.order_list, name="order_list"),
    path("bestellungen/erfassen/", admin_views.order_create, name="order_create"),
    path("bestellung/<uuid:order_id>/", admin_views.order_detail, name="order_detail"),
    path("bestellung/<uuid:order_id>/bearbeiten/", admin_views.order_edit, name="order_edit"),
    path("bestellung/<uuid:order_id>/rechnung/", admin_views.invoice, name="invoice"),
    path("auswertung/", admin_views.aggregation, name="aggregation"),
    path("auswertung/export.csv", admin_views.aggregation_export, name="aggregation_export"),
]
