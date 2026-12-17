from django.urls import path

from . import views

app_name = "members"
urlpatterns = [
    path("", views.types, name="types"),
    path("anlegen/", views.type_create, name="type_create"),
    path("<str:key>/archivieren/", views.type_archive, name="type_archive"),
    path("<str:key>/", views.type_detail, name="type_detail"),
]
