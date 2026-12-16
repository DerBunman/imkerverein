from django.urls import path

from . import protected_document_views as views

app_name = "protected_docs"
urlpatterns = [
    path("", views.index, name="index"),
    path("meine/", views.index, {"audience": "own"}, name="own"),
    path("verein/", views.index, {"audience": "shared"}, name="shared"),
    path("datei/<uuid:key>/", views.download, name="download"),
    path("verwaltung/", views.admin_index, name="admin_index"),
    path("verwaltung/anlegen/", views.create, name="create"),
    path("verwaltung/mitglied/<uuid:member_key>/anlegen/", views.create, name="create_personal"),
    path("verwaltung/<uuid:key>/", views.detail, name="detail"),
    path("verwaltung/<uuid:key>/version/<int:revision>/", views.preview, name="preview"),
]
