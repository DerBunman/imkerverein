from django.urls import path

from . import import_views

app_name = "member_import"
urlpatterns = [
    path("", import_views.index, name="index"),
    path("vorlage/", import_views.template, name="template"),
]
