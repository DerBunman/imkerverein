from django.urls import path

from . import views

app_name = "annualcycle"
urlpatterns = [
    path("", views.index, name="index"),
    path("neu/", views.create, name="create"),
    path("<int:version_id>/bearbeiten/", views.edit, name="edit"),
    path("<int:version_id>/aktivieren/", views.activate, name="activate"),
]
