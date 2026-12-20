from django.urls import path

from . import admin_views

app_name = "circulars_admin"
urlpatterns = [
    path("", admin_views.index, name="index"),
    path("neu/", admin_views.create, name="create"),
    path("<uuid:circular_id>/", admin_views.detail, name="detail"),
    path("<uuid:circular_id>/bearbeiten/", admin_views.edit, name="edit"),
    path("<uuid:circular_id>/vorschau/", admin_views.preview, name="preview"),
    path("<uuid:circular_id>/versenden/", admin_views.send, name="send"),
    path("<uuid:circular_id>/linkziele/", admin_views.editor_targets, name="editor_targets"),
    path("<uuid:circular_id>/linkpruefung/", admin_views.editor_link_check, name="editor_link_check"),
]
