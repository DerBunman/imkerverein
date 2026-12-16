from django.urls import path

from . import views

app_name = "fees"
urlpatterns = [
    path("", views.index, name="index"),
    path("anlegen/", views.schedule_create, name="create"),
    path("katalog/<str:kind>/", views.catalog_list, name="catalog"),
    path("katalog/<str:kind>/anlegen/", views.catalog_edit, name="catalog_create"),
    path("katalog/<str:kind>/<int:key>/", views.catalog_edit, name="catalog_edit"),
    path("<int:schedule_id>/", views.schedule_detail, name="detail"),
    path("<int:schedule_id>/kopieren/", views.schedule_create, name="copy"),
    path("<int:schedule_id>/neue-version/", views.schedule_create, {"new_version": True}, name="new_version"),
    path("<int:schedule_id>/bearbeiten/", views.schedule_edit, name="edit"),
    path("<int:schedule_id>/freigeben/", views.schedule_approve, name="approve"),
    path("<int:schedule_id>/vorschau/", views.preview, name="preview"),
    path("<int:schedule_id>/tarife/anlegen/", views.rate_edit, name="rate_create"),
    path("<int:schedule_id>/tarife/<int:rate_id>/", views.rate_edit, name="rate_edit"),
]
